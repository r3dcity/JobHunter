"""JobHunter CLI and scheduled daemon entrypoint."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path

import typer
from apscheduler.schedulers.blocking import BlockingScheduler
from rich.console import Console
from rich.logging import RichHandler

from jobhunter.apply.adaptive_agent import AdaptiveDOMFormAgent
from jobhunter.apply.ats_router import ExternalATSRouter
from jobhunter.apply.easy_apply import apply_to_linkedin_job
from jobhunter.apply.linkedin_scraper import iter_profile_jobs, passes_static_filters
from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.apply.session import BrowserSessionManager
from jobhunter.config import Settings, load_candidate_kb, load_search_config
from jobhunter.cv.docx_parser import parse_docx_cv
from jobhunter.cv.tailor import CVTailorService
from jobhunter.db.models import ApplicationStatus
from jobhunter.db.repository import Repository
from jobhunter.gmail.classifier import EmailClassifier
from jobhunter.gmail.email_alerter import EmailAlerter
from jobhunter.gmail.watcher import GmailWatcher
from jobhunter.google.auth import (
    build_drive_service,
    build_gmail_service,
    build_sheets_service,
    get_google_credentials,
)
from jobhunter.google.cv_fetcher import MasterCVFetcher
from jobhunter.google.cv_uploader import TailoredCVUploader
from jobhunter.google.sheets_sync import GoogleSheetsTracker
from jobhunter.llm.gemini_client import GeminiClient

app = typer.Typer(help="JobHunter automated LinkedIn & ATS job application engine.")
console = Console()


def _configure_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(console=console, rich_tracebacks=True)],
    )


def _build_google_clients(settings: Settings, repo: Repository):
    creds = get_google_credentials(settings.google_credentials_path, settings.google_token_path)
    drive = build_drive_service(creds)
    sheets = build_sheets_service(creds)
    gmail = build_gmail_service(creds)

    tracker = GoogleSheetsTracker(
        sheets_service=sheets,
        repo=repo,
        sheet_id=settings.google_sheet_id,
        tab_name=settings.google_sheet_tab_name,
    )
    tracker.ensure_headers()
    return drive, sheets, gmail, tracker


@app.command("auth-google")
def auth_google() -> None:
    """Run interactive Google OAuth2 authorization and verify Google Sheet headers."""
    _configure_logging()
    settings = Settings()
    settings.ensure_dirs()
    repo = Repository(settings.database_url)
    _build_google_clients(settings, repo)
    console.print("[green]Google Drive, Sheets, and Gmail authorized successfully.[/green]")


@app.command("login-linkedin")
def login_linkedin() -> None:
    """Open a persistent Chromium window so you can log in to LinkedIn once manually."""
    _configure_logging()
    settings = Settings()
    settings.ensure_dirs()

    async def _run() -> None:
        async with BrowserSessionManager(settings.browser_user_data_dir, headless=False) as mgr:
            page = await mgr.new_page()
            await page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
            console.print(
                "[yellow]Complete LinkedIn login in the opened browser window, "
                "then press ENTER here to save the session.[/yellow]"
            )
            input()
            ok = await mgr.verify_linkedin_logged_in(page)
            if ok:
                console.print("[green]LinkedIn session verified and saved.[/green]")
            else:
                console.print("[red]LinkedIn login was not detected. Please try again.[/red]")

    asyncio.run(_run())


@app.command("sync-cv")
def sync_cv() -> None:
    """Fetch the latest Master CV (.docx) from Google Drive."""
    _configure_logging()
    settings = Settings()
    settings.ensure_dirs()
    repo = Repository(settings.database_url)
    drive, _, _, _ = _build_google_clients(settings, repo)
    fetcher = MasterCVFetcher(drive, repo, settings.data_dir / "master_cv")
    result = fetcher.sync_master_cv(settings.google_master_cv_file_id)
    console.print(
        f"[green]Master CV synced:[/green] {result.local_path} (updated={result.updated})"
    )


@app.command("poll-gmail")
def poll_gmail() -> None:
    """Poll Gmail once for application replies, update Google Sheet, and send email alerts."""
    _configure_logging()
    settings = Settings()
    settings.ensure_dirs()
    repo = Repository(settings.database_url)
    _, _, gmail, tracker = _build_google_clients(settings, repo)

    llm = GeminiClient(
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
        thinking_level=settings.gemini_thinking_level,
    )
    classifier = EmailClassifier(llm=llm, alert_on_rejection=settings.alert_on_rejection)
    alerter = EmailAlerter(
        gmail_service=gmail,
        repo=repo,
        email_to=settings.alert_email_to,
        email_from=settings.alert_email_from,
        sheet_id=settings.google_sheet_id,
    )
    watcher = GmailWatcher(
        gmail_service=gmail,
        repo=repo,
        classifier=classifier,
        alerter=alerter,
        sheets_tracker=tracker,
    )
    count = watcher.poll_once()
    console.print(f"[green]Gmail poll complete.[/green] Processed {count} new message(s).")


async def _run_apply_cycle(settings: Settings, dry_run_override: bool | None = None) -> int:
    settings.ensure_dirs()
    dry_run = settings.dry_run if dry_run_override is None else dry_run_override
    repo = Repository(settings.database_url)
    search_cfg = load_search_config(settings.search_profiles_path)
    kb = load_candidate_kb(settings.candidate_kb_path)

    drive, _, gmail, tracker = _build_google_clients(settings, repo)
    fetcher = MasterCVFetcher(drive, repo, settings.data_dir / "master_cv")
    master_cv = fetcher.sync_master_cv(settings.google_master_cv_file_id)
    parsed_cv = parse_docx_cv(master_cv.local_path)

    llm = GeminiClient(
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
        thinking_level=settings.gemini_thinking_level,
    )
    tailor_svc = CVTailorService(
        llm=llm,
        candidate_kb=kb,
        output_dir=settings.data_dir / "tailored_cvs",
    )
    uploader = TailoredCVUploader(drive, settings.google_tailored_cv_folder_id)
    alerter = EmailAlerter(
        gmail_service=gmail,
        repo=repo,
        email_to=settings.alert_email_to,
        email_from=settings.alert_email_from,
        sheet_id=settings.google_sheet_id,
    )
    rate_limiter = RateLimiter(
        daily_cap=settings.daily_application_cap,
        min_action_delay_sec=settings.min_action_delay_sec,
        max_action_delay_sec=settings.max_action_delay_sec,
        min_between_apps_sec=settings.min_between_apps_sec,
        max_between_apps_sec=settings.max_between_apps_sec,
    )
    adaptive_agent = AdaptiveDOMFormAgent(
        llm=llm,
        candidate_kb=kb,
        rate_limiter=rate_limiter,
        screenshot_dir=settings.data_dir / "screenshots",
    )
    ats_router = ExternalATSRouter(candidate_kb=kb, adaptive_agent=adaptive_agent)

    applied_count = 0
    async with BrowserSessionManager(settings.browser_user_data_dir, headless=settings.headless) as mgr:
        search_page = await mgr.new_page()
        if not await mgr.verify_linkedin_logged_in(search_page):
            console.print("[red]LinkedIn not logged in. Run `jobhunter login-linkedin` first.[/red]")
            return 0

        retryable_statuses = {
            ApplicationStatus.DISCOVERED,
            ApplicationStatus.TAILORING_CV,
            ApplicationStatus.APPLYING,
            ApplicationStatus.FAILED,
        }

        for profile in search_cfg.profiles:
            if not profile.enabled:
                continue
            if not rate_limiter.can_apply(repo.count_applications_today()):
                return applied_count

            known_ids = {
                a.linkedin_job_id
                for a in repo.list_applications()
                if a.status not in retryable_statuses
            }
            async for job in iter_profile_jobs(
                search_page,
                profile,
                rate_limiter,
                screenshot_dir=settings.data_dir / "screenshots",
                skip_job_ids=known_ids,
            ):
                if not rate_limiter.can_apply(repo.count_applications_today()):
                    return applied_count

                existing_app = repo.get_application_by_linkedin_id(job.linkedin_job_id)
                if existing_app is not None and existing_app.status not in retryable_statuses:
                    logging.info("Skipping %s (%s): already processed.", job.company, job.linkedin_job_id)
                    continue

                job_t0 = asyncio.get_running_loop().time()
                try:
                    ok, reject_reason = passes_static_filters(job, search_cfg.filters)
                    if not ok:
                        logging.info("Skipping %s — %s: %s", job.company, job.role_title, reject_reason)
                        repo.upsert_application(
                            linkedin_job_id=job.linkedin_job_id,
                            company=job.company,
                            role_title=job.role_title,
                            location=job.location,
                            job_url=job.job_url,
                            job_description=job.job_description,
                            status=ApplicationStatus.SKIPPED_LOW_MATCH,
                            fit_reasoning=reject_reason,
                        )
                        continue

                    app_record = repo.upsert_application(
                        linkedin_job_id=job.linkedin_job_id,
                        company=job.company,
                        role_title=job.role_title,
                        location=job.location,
                        platform="LinkedIn Easy Apply" if job.is_easy_apply else "External ATS",
                        job_url=job.job_url,
                        job_description=job.job_description,
                        status=ApplicationStatus.TAILORING_CV,
                    )

                    logging.info(
                        "Scoring & adapting CV keywords for %s — %s (%s)...",
                        job.company,
                        job.role_title,
                        job.linkedin_job_id,
                    )
                    artifact = await asyncio.to_thread(
                        tailor_svc.tailor_for_job,
                        master_docx_path=master_cv.local_path,
                        job_id=job.linkedin_job_id,
                        company=job.company,
                        role_title=job.role_title,
                        job_description=job.job_description,
                        render_pdf=True,
                        parsed_cv=parsed_cv,
                    )

                    min_score = max(settings.min_fit_score, search_cfg.filters.min_fit_score)
                    if artifact.fit_score < min_score:
                        logging.info(
                            "Skipping %s — %s: fit_score=%d < min_score=%d (%s)",
                            job.company,
                            job.role_title,
                            artifact.fit_score,
                            min_score,
                            artifact.fit_reasoning,
                        )
                        repo.update_application(
                            app_record.application_id,
                            fit_score=artifact.fit_score,
                            fit_reasoning=artifact.fit_reasoning,
                            status=ApplicationStatus.SKIPPED_LOW_MATCH,
                        )
                        continue

                    assert artifact.pdf_path is not None
                    logging.info(
                        "Applying to %s — %s (fit_score=%d, dry_run=%s)...",
                        job.company,
                        job.role_title,
                        artifact.fit_score,
                        dry_run,
                    )

                    # Upload tailored CV to Google Drive concurrently while Playwright fills the form
                    upload_task = asyncio.create_task(
                        asyncio.to_thread(uploader.upload_pdf, artifact.pdf_path)
                    )
                    (outcome, ext_url), uploaded = await asyncio.gather(
                        apply_to_linkedin_job(
                            page=search_page,
                            job_url=job.job_url,
                            company=job.company,
                            role_title=job.role_title,
                            cv_pdf_path=artifact.pdf_path,
                            cv_summary_text=parsed_cv.full_text,
                            adaptive_agent=adaptive_agent,
                            ats_router=ats_router,
                            rate_limiter=rate_limiter,
                            dry_run=dry_run,
                            linkedin_job_id=job.linkedin_job_id,
                        ),
                        upload_task,
                    )

                    repo.record_tailored_cv(
                        application_db_id=app_record.id,
                        master_cv_checksum=master_cv.checksum,
                        docx_path=str(artifact.docx_path),
                        pdf_path=str(artifact.pdf_path),
                        drive_file_id=uploaded.file_id,
                        drive_url=uploaded.web_view_link,
                        page_count=artifact.page_count,
                        keywords_added=", ".join(artifact.keywords_emphasized),
                    )

                    elapsed_s = asyncio.get_running_loop().time() - job_t0
                    if outcome.success:
                        new_status = (
                            ApplicationStatus.DRY_RUN_READY
                            if outcome.dry_run
                            else ApplicationStatus.APPLIED
                        )
                        updated = repo.update_application(
                            app_record.application_id,
                            platform=outcome.platform,
                            external_url=ext_url,
                            fit_score=artifact.fit_score,
                            fit_reasoning=artifact.fit_reasoning,
                            tailored_cv_local_path=str(artifact.pdf_path),
                            tailored_cv_drive_url=uploaded.web_view_link,
                            status=new_status,
                            applied_at=datetime.now(timezone.utc),
                            notes=(
                                ("Dry-run verified: " + outcome.screenshot_path)
                                if outcome.dry_run
                                else ""
                            ),
                        )
                        tracker.sync_application(updated)
                        applied_count += 1
                        logging.info(
                            "Completed %s — %s in %.1fs -> status=%s",
                            job.company,
                            job.role_title,
                            elapsed_s,
                            new_status.value,
                        )
                    else:
                        logging.warning(
                            "Manual action needed for %s — %s (%.1fs): %s",
                            job.company,
                            job.role_title,
                            elapsed_s,
                            outcome.blocker_reason,
                        )
                        updated = repo.update_application(
                            app_record.application_id,
                            platform=outcome.platform,
                            external_url=ext_url,
                            fit_score=artifact.fit_score,
                            fit_reasoning=artifact.fit_reasoning,
                            tailored_cv_local_path=str(artifact.pdf_path),
                            tailored_cv_drive_url=uploaded.web_view_link,
                            status=ApplicationStatus.ACTION_NEEDED_MANUAL,
                            notes=outcome.blocker_reason,
                        )
                        tracker.sync_application(updated)
                        if settings.alert_email_to:
                            alerter.send_manual_apply_packet(
                                app=updated,
                                reason=outcome.blocker_reason,
                                drafted_answers=outcome.drafted_answers,
                            )
                except Exception as exc:
                    logging.exception(
                        "Error processing job %s (%s — %s): %s",
                        job.linkedin_job_id,
                        job.company,
                        job.role_title,
                        exc,
                    )
                    continue

                await rate_limiter.between_applications_pause()

    return applied_count


@app.command("apply-once")
def apply_once(
    dry_run: bool | None = typer.Option(
        None,
        "--dry-run/--live",
        help="Override DRY_RUN from .env (defaults to DRY_RUN in .env).",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable debug logging."),
) -> None:
    """Run one LinkedIn + External ATS discovery and application cycle."""
    _configure_logging(verbose=verbose)
    settings = Settings()
    effective_dry_run = settings.dry_run if dry_run is None else dry_run
    console.print(f"[cyan]Starting apply cycle (dry_run={effective_dry_run})...[/cyan]")
    count = asyncio.run(_run_apply_cycle(settings, dry_run_override=effective_dry_run))
    console.print(f"[green]Apply cycle finished.[/green] Completed {count} application(s).")


@app.command("run-daemon")
def run_daemon() -> None:
    """Start the continuous scheduler for both Gmail response tracking and job applications."""
    _configure_logging()
    settings = Settings()
    scheduler = BlockingScheduler()
    scheduler.add_job(
        poll_gmail,
        "interval",
        minutes=settings.gmail_poll_interval_minutes,
        id="gmail_watcher",
    )
    scheduler.add_job(
        lambda: asyncio.run(_run_apply_cycle(settings)),
        "interval",
        minutes=settings.apply_interval_minutes,
        id="apply_cycle",
    )
    console.print(
        f"[green]JobHunter daemon started[/green] "
        f"(Gmail poll every {settings.gmail_poll_interval_minutes}m, "
        f"Apply cycle every {settings.apply_interval_minutes}m, dry_run={settings.dry_run})."
    )
    scheduler.start()


if __name__ == "__main__":
    app()
