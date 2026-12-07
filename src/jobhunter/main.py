"""JobHunter CLI and scheduled daemon entrypoint."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from apscheduler.schedulers.blocking import BlockingScheduler
from rich.console import Console
from rich.logging import RichHandler

if TYPE_CHECKING:
    from jobhunter.web.telemetry import TelemetryHub

from jobhunter.apply.adaptive_agent import AdaptiveDOMFormAgent
from jobhunter.apply.ats_router import ExternalATSRouter, UniversalApplicationExecutor
from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.apply.session import BrowserSessionManager
from jobhunter.config import Settings, load_candidate_kb, load_search_config
from jobhunter.cv.docx_parser import parse_docx_cv
from jobhunter.cv.tailor import CVTailorService, prepare_master_cv_file
from jobhunter.dashboard import DashboardLogHandler, dashboard_state, start_dashboard_background
from jobhunter.db.models import ApplicationStatus
from jobhunter.db.repository import Repository
from jobhunter.fit.calibrator import calibrate_from_repository
from jobhunter.fit.engine import HybridFitEngine
from jobhunter.fit.laya_decider import LayaDecider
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
from jobhunter.matching.experience_matcher import evaluate_static_experience_filter
from jobhunter.scrapers.ats_feeds import DirectATSScraper
from jobhunter.scrapers.base import passes_static_filters_discovered
from jobhunter.scrapers.cee_boards import (
    BestJobsScraper,
    DevJobScraper,
    EJobsScraper,
    JustJoinItScraper,
    NoFluffJobsScraper,
)
from jobhunter.scrapers.global_boards import (
    JobSpyBoardScraper,
    RemoteOKScraper,
    WellfoundScraper,
    WeWorkRemotelyScraper,
)
from jobhunter.scrapers.linkedin import LinkedInJobScraper
from jobhunter.scrapers.orchestrator import MultiSourceOrchestrator

app = typer.Typer(help="JobHunter automated LinkedIn & ATS job application engine.")
console = Console()
_apply_lock = threading.Lock()
_gmail_lock = threading.Lock()
_laya_lock = threading.Lock()
_laya_singleton: LayaDecider | None = None


def _get_laya_decider(settings: Settings) -> LayaDecider:
    global _laya_singleton
    with _laya_lock:
        if _laya_singleton is None:
            _laya_singleton = LayaDecider(
                model_name=settings.laya_model,
                device=settings.laya_device,
                calibration_path=settings.data_dir / "fit_calibration.json",
            )
        return _laya_singleton


def _configure_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger()
    if not any(isinstance(h, RichHandler) for h in root.handlers):
        logging.basicConfig(
            level=level,
            format="%(message)s",
            datefmt="[%X]",
            handlers=[RichHandler(console=console, rich_tracebacks=True)],
        )
    else:
        root.setLevel(level)

    if not any(isinstance(h, DashboardLogHandler) for h in root.handlers):
        root.addHandler(DashboardLogHandler(dashboard_state))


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


def _poll_gmail_once(settings: Settings) -> int:
    settings.ensure_dirs()
    repo = Repository(settings.database_url)
    dashboard_state.set_phase("Polling Gmail", "Checking Gmail inbox for recruiter & ATS responses...")
    try:
        _, _, gmail, tracker = _build_google_clients(settings, repo)
        llm = GeminiClient(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            thinking_level=settings.gemini_thinking_level,
        )
        laya_decider = _get_laya_decider(settings) if settings.laya_gmail_enabled else None
        classifier = EmailClassifier(
            llm=llm,
            alert_on_rejection=settings.alert_on_rejection,
            laya_decider=laya_decider,
        )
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
        logging.info("Gmail poll complete. Processed %d new message(s).", count)
        return count
    finally:
        if not _apply_lock.locked():
            dashboard_state.set_phase("Idle", "Waiting for next scheduled cycle", clear_job=True)


@app.command("poll-gmail")
def poll_gmail() -> None:
    """Poll Gmail once for application replies, update Google Sheet, and send email alerts."""
    _configure_logging()
    settings = Settings()
    count = _poll_gmail_once(settings)
    console.print(f"[green]Gmail poll complete.[/green] Processed {count} new message(s).")


async def _run_apply_cycle(
    settings: Settings,
    dry_run_override: bool | None = None,
    telemetry: TelemetryHub | None = None,
    sources_override: list[str] | None = None,
) -> int:
    settings.ensure_dirs()
    dry_run = settings.dry_run if dry_run_override is None else dry_run_override
    repo = Repository(settings.database_url)
    search_cfg = load_search_config(settings.search_profiles_path)
    kb = load_candidate_kb(settings.candidate_kb_path)

<<<<<<< Updated upstream
    dashboard_state.configure(
        dry_run=dry_run,
        adapt_cv=settings.adapt_cv,
        daily_cap=settings.daily_application_cap,
        min_fit_score=settings.min_fit_score,
        apply_interval_minutes=settings.apply_interval_minutes,
        gmail_interval_minutes=settings.gmail_poll_interval_minutes,
        sheet_id=settings.google_sheet_id,
    )
    dashboard_state.set_phase("Syncing Master CV", "Checking Google Drive for Master CV updates...", clear_job=True)
=======
    dev_yoe = settings.effective_years_experience(kb)
    max_over_yoe = settings.effective_max_over_years()
    max_under_yoe = settings.effective_max_under_years()
    # Keep CandidateKB synchronized with .env DEVELOPER_YEARS_EXPERIENCE for form filling
    kb.preferences.total_years_experience = int(round(dev_yoe))

    global_sources = (
        [s.strip().lower() for s in sources_override if s.strip()]
        if sources_override
        else settings.parsed_enabled_sources
    )

    def _emit(
        message: str,
        *,
        level: str = "info",
        phase: str | None = None,
        company: str = "",
        role_title: str = "",
        linkedin_job_id: str = "",
        application_id: str = "",
    ) -> None:
        if telemetry is not None:
            telemetry.emit_action(
                message,
                level=level,  # type: ignore[arg-type]
                phase=phase,  # type: ignore[arg-type]
                company=company,
                role_title=role_title,
                linkedin_job_id=linkedin_job_id,
                application_id=application_id,
            )

    if telemetry is not None:
        telemetry.set_phase(
            "syncing_cv",
            "Syncing Master CV from Google Drive",
            is_running=True,
            clear_job=True,
            last_error="",
        )
        telemetry.clear_countdown()
        _emit("Starting apply cycle & syncing Master CV", phase="syncing_cv")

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
        dev_yoe=dev_yoe,
        experience_max_over=max_over_yoe,
        experience_max_under=max_under_yoe,
        experience_allow_unspecified=settings.experience_allow_unspecified,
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
        vision_fallback_enabled=settings.vision_fallback_enabled,
        max_vision_calls=settings.max_vision_calls_per_app,
        repo=repo,
    )
    ats_router = ExternalATSRouter(candidate_kb=kb, adaptive_agent=adaptive_agent)
    app_executor = UniversalApplicationExecutor(
        adaptive_agent=adaptive_agent,
        ats_router=ats_router,
        rate_limiter=rate_limiter,
    )
>>>>>>> Stashed changes

    try:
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
        laya_for_fit = (
            _get_laya_decider(settings) if settings.fit_engine != "gemini" else None
        )
        fit_engine = HybridFitEngine(
            candidate_kb=kb,
            laya_decider=laya_for_fit,
            gemini_scorer=lambda c, r, jd, cv: (
                (res := tailor_svc.score_for_job(company=c, role_title=r, job_description=jd, cv_text=cv)).fit_score,
                res.fit_reasoning,
            ),
            mode=settings.fit_engine,
            escalate_to_gemini=settings.laya_escalate_to_gemini,
            calibration_path=settings.data_dir / "fit_calibration.json",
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

<<<<<<< Updated upstream
        master_cv_apply_path: Path | None = None
        master_cv_drive_url = (
            f"https://drive.google.com/file/d/{settings.google_master_cv_file_id}/view"
            if settings.google_master_cv_file_id
            else ""
        )
        if not settings.adapt_cv:
            master_cv_apply_path = await asyncio.to_thread(
                prepare_master_cv_file, master_cv.local_path, master_cv.checksum
            )
            logging.info(
                "ADAPT_CV=false -> Applying directly with Master CV (%s)",
                master_cv_apply_path.name,
            )
=======
    applied_count = 0
    if telemetry is not None:
        telemetry.set_phase("searching", "Launching multi-source browser session", is_running=True)
    async with BrowserSessionManager(settings.browser_user_data_dir, headless=settings.headless) as mgr:
        search_page = await mgr.new_page()
        linkedin_authenticated = False
        if "linkedin" in global_sources:
            linkedin_authenticated = await mgr.verify_linkedin_logged_in(search_page)
            if not linkedin_authenticated:
                logging.warning(
                    "LinkedIn session not authenticated — skipping LinkedIn source for this cycle "
                    "(run `jobhunter login-linkedin` to enable LinkedIn)."
                )
                if telemetry is not None:
                    _emit(
                        "LinkedIn not logged in; continuing with non-LinkedIn sources",
                        level="warning",
                        phase="searching",
                    )

        orchestrator = MultiSourceOrchestrator(
            http_scrapers=[
                DirectATSScraper(
                    configured_slugs=search_cfg.ats_company_slugs,
                    repo=repo,
                ),
                DevJobScraper(),
                NoFluffJobsScraper(),
                JustJoinItScraper(),
                RemoteOKScraper(),
                WeWorkRemotelyScraper(),
                JobSpyBoardScraper(site_name="indeed"),
                JobSpyBoardScraper(site_name="glassdoor"),
                EJobsScraper(browser_context=search_page.context),
                BestJobsScraper(browser_context=search_page.context),
            ],
            browser_scrapers=[
                *(
                    [
                        LinkedInJobScraper(
                            page=search_page,
                            rate_limiter=rate_limiter,
                            screenshot_dir=settings.data_dir / "screenshots",
                        )
                    ]
                    if linkedin_authenticated
                    else []
                ),
                WellfoundScraper(browser_context=search_page.context),
            ],
        )
>>>>>>> Stashed changes

        applied_count = 0
        async with BrowserSessionManager(settings.browser_user_data_dir, headless=settings.headless) as mgr:
            search_page = await mgr.new_page()
            dashboard_state.set_phase("Verifying Session", "Checking LinkedIn authentication...")
            if not await mgr.verify_linkedin_logged_in(search_page):
                console.print("[red]LinkedIn not logged in. Run `jobhunter login-linkedin` first.[/red]")
                return 0

<<<<<<< Updated upstream
            retryable_statuses = {
                ApplicationStatus.DISCOVERED,
                ApplicationStatus.TAILORING_CV,
                ApplicationStatus.APPLYING,
                ApplicationStatus.FAILED,
            }

            for profile in search_cfg.profiles:
                if not profile.enabled:
                    continue
=======
        for profile in search_cfg.profiles:
            if not profile.enabled:
                continue
            if not rate_limiter.can_apply(repo.count_applications_today()):
                if telemetry is not None:
                    telemetry.set_phase(
                        "cap_reached",
                        f"Daily cap reached ({settings.daily_application_cap}/{settings.daily_application_cap})",
                        is_running=False,
                        clear_job=True,
                    )
                    _emit("Daily application cap reached", level="warning", phase="cap_reached")
                return applied_count

            profile_sources = set(
                [s.strip().lower() for s in profile.sources if s.strip()]
                if profile.sources and not sources_override
                else global_sources
            )
            if not linkedin_authenticated:
                profile_sources.discard("linkedin")

            if telemetry is not None:
                telemetry.set_phase(
                    "searching",
                    f"Searching {', '.join(sorted(profile_sources))} for '{profile.name}' ({profile.keywords})",
                    is_running=True,
                    current_profile=profile.name,
                    clear_job=True,
                )
                _emit(f"Scanning profile '{profile.name}' across {len(profile_sources)} source(s)", phase="searching")

            existing_apps = repo.list_applications()
            known_ids = {
                a.linkedin_job_id
                for a in existing_apps
                if a.status not in retryable_statuses
            } | {
                a.source_job_id
                for a in existing_apps
                if a.source_job_id and a.status not in retryable_statuses
            }
            existing_fingerprints = {
                a.dedup_fingerprint
                for a in existing_apps
                if a.dedup_fingerprint and a.status not in retryable_statuses
            }

            async for job in orchestrator.iter_profile_jobs(
                profile,
                enabled_sources=profile_sources,
                skip_ids=known_ids,
                existing_fingerprints=existing_fingerprints,
            ):
>>>>>>> Stashed changes
                if not rate_limiter.can_apply(repo.count_applications_today()):
                    if telemetry is not None:
                        telemetry.set_phase(
                            "cap_reached",
                            f"Daily cap reached ({settings.daily_application_cap}/{settings.daily_application_cap})",
                            is_running=False,
                            clear_job=True,
                        )
                        _emit("Daily application cap reached", level="warning", phase="cap_reached")
                    return applied_count

<<<<<<< Updated upstream
                dashboard_state.set_phase(
                    "Scraping LinkedIn",
                    f"Scanning listings for profile '{profile.name}' ({profile.keywords})",
                    profile=profile.name,
                    clear_job=True,
                )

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

                    platform_label = "LinkedIn Easy Apply" if job.is_easy_apply else "External ATS"
                    job_meta = {
                        "job_id": job.linkedin_job_id,
                        "company": job.company,
                        "role_title": job.role_title,
                        "platform": platform_label,
                        "fit_score": 0,
                    }

                    job_t0 = asyncio.get_running_loop().time()
                    try:
                        ok, reject_reason = passes_static_filters(job, search_cfg.filters)
                        if not ok:
                            logging.info("Skipping %s — %s: %s", job.company, job.role_title, reject_reason)
                            repo.upsert_application(
=======
                existing_app = repo.find_duplicate_application(
                    source=job.source,
                    source_job_id=job.source_job_id,
                    dedup_fingerprint=job.dedup_fingerprint,
                )
                if existing_app is not None and existing_app.status not in retryable_statuses:
                    logging.info(
                        "Skipping %s — %s (%s): already processed via %s.",
                        job.company,
                        job.role_title,
                        job.source,
                        existing_app.source,
                    )
                    continue

                job_t0 = asyncio.get_running_loop().time()
                default_platform = (
                    "LinkedIn Easy Apply"
                    if (job.source == "linkedin" and job.is_easy_apply)
                    else job.source.title()
                )
                try:
                    if telemetry is not None:
                        from jobhunter.web.schemas import CurrentJobInfo

                        telemetry.set_phase(
                            "filtering",
                            f"Evaluating {job.company} — {job.role_title} ({job.source})",
                            current_job=CurrentJobInfo(
>>>>>>> Stashed changes
                                linkedin_job_id=job.linkedin_job_id,
                                company=job.company,
                                role_title=job.role_title,
                                location=job.location,
<<<<<<< Updated upstream
                                job_url=job.job_url,
                                job_description=job.job_description,
                                status=ApplicationStatus.SKIPPED_LOW_MATCH,
                                fit_reasoning=reject_reason,
                            )
                            continue

                        app_record = repo.upsert_application(
=======
                                platform=default_platform,
                            ),
                        )
                    ok, reject_reason = passes_static_filters_discovered(job, search_cfg.filters)
                    if not ok:
                        logging.info("Skipping %s — %s: %s", job.company, job.role_title, reject_reason)
                        skipped_app = repo.upsert_application(
>>>>>>> Stashed changes
                            linkedin_job_id=job.linkedin_job_id,
                            source=job.source,
                            source_job_id=job.source_job_id,
                            company=job.company,
                            role_title=job.role_title,
                            location=job.location,
<<<<<<< Updated upstream
                            platform=platform_label,
=======
                            platform=default_platform,
>>>>>>> Stashed changes
                            job_url=job.job_url,
                            external_url=job.apply_url,
                            job_description=job.job_description,
<<<<<<< Updated upstream
                            status=(
                                ApplicationStatus.TAILORING_CV
                                if settings.adapt_cv
                                else ApplicationStatus.APPLYING
=======
                            status=ApplicationStatus.SKIPPED_LOW_MATCH,
                            fit_reasoning=reject_reason,
                        )
                        if telemetry is not None:
                            telemetry.publish_application(skipped_app)
                            _emit(
                                f"Skipped {job.company} — {job.role_title}: {reject_reason}",
                                level="warning",
                                phase="filtering",
                                company=job.company,
                                role_title=job.role_title,
                                linkedin_job_id=job.linkedin_job_id,
                                application_id=skipped_app.application_id,
                            )
                        continue

                    # Stage-1 zero-token YoE & title seniority pre-filter
                    stage1_yoe = evaluate_static_experience_filter(
                        role_title=job.role_title,
                        job_description=job.job_description,
                        dev_yoe=dev_yoe,
                        max_over=max_over_yoe,
                        max_under=max_under_yoe,
                        stated_seniority=job.stated_seniority,
                    )
                    if not stage1_yoe.allowed:
                        logging.info(
                            "Skipping %s — %s (Stage-1 YoE): %s",
                            job.company,
                            job.role_title,
                            stage1_yoe.reason,
                        )
                        skipped_yoe = repo.upsert_application(
                            linkedin_job_id=job.linkedin_job_id,
                            source=job.source,
                            source_job_id=job.source_job_id,
                            company=job.company,
                            role_title=job.role_title,
                            location=job.location,
                            platform=default_platform,
                            job_url=job.job_url,
                            external_url=job.apply_url,
                            job_description=job.job_description,
                            required_yoe_min=stage1_yoe.req_min_years,
                            required_yoe_max=stage1_yoe.req_max_years,
                            status=ApplicationStatus.SKIPPED_EXPERIENCE,
                            fit_reasoning=stage1_yoe.reason,
                        )
                        if telemetry is not None:
                            telemetry.publish_application(skipped_yoe)
                            _emit(
                                f"Experience mismatch ({job.company} — {job.role_title}): {stage1_yoe.reason}",
                                level="warning",
                                phase="filtering",
                                company=job.company,
                                role_title=job.role_title,
                                linkedin_job_id=job.linkedin_job_id,
                                application_id=skipped_yoe.application_id,
                            )
                        continue

                    app_record = repo.upsert_application(
                        linkedin_job_id=job.linkedin_job_id,
                        source=job.source,
                        source_job_id=job.source_job_id,
                        company=job.company,
                        role_title=job.role_title,
                        location=job.location,
                        platform=default_platform,
                        job_url=job.job_url,
                        external_url=job.apply_url,
                        job_description=job.job_description,
                        required_yoe_min=stage1_yoe.req_min_years,
                        required_yoe_max=stage1_yoe.req_max_years,
                        status=(
                            ApplicationStatus.TAILORING_CV
                            if settings.adapt_cv
                            else ApplicationStatus.APPLYING
                        ),
                    )

                    min_score = settings.min_fit_score

                    if telemetry is not None:
                        from jobhunter.web.schemas import CurrentJobInfo

                        telemetry.publish_application(app_record)
                        telemetry.set_phase(
                            "tailoring_cv" if settings.adapt_cv else "applying",
                            (
                                f"Tailoring CV for {job.company} — {job.role_title}"
                                if settings.adapt_cv
                                else f"Preparing application for {job.company} — {job.role_title}"
                            ),
                            current_job=CurrentJobInfo(
                                application_id=app_record.application_id,
                                linkedin_job_id=job.linkedin_job_id,
                                company=job.company,
                                role_title=job.role_title,
                                location=job.location,
                                platform=app_record.platform,
                            ),
                        )

                    if settings.adapt_cv:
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
                        fit_score = artifact.fit_score
                        fit_reasoning = artifact.fit_reasoning

                        if not artifact.experience_allowed:
                            yoe_skip = repo.update_application(
                                app_record.application_id,
                                fit_score=fit_score,
                                fit_reasoning=artifact.experience_reasoning or fit_reasoning,
                                required_yoe_min=artifact.required_min_years,
                                required_yoe_max=artifact.required_max_years,
                                status=ApplicationStatus.SKIPPED_EXPERIENCE,
                            )
                            if telemetry is not None:
                                telemetry.publish_application(yoe_skip)
                                _emit(
                                    f"Experience mismatch ({job.company} — {job.role_title}): {artifact.experience_reasoning}",
                                    level="warning",
                                    phase="filtering",
                                    company=job.company,
                                    role_title=job.role_title,
                                    linkedin_job_id=job.linkedin_job_id,
                                    application_id=app_record.application_id,
                                )
                            continue

                        if fit_score < min_score:
                            logging.info(
                                "Skipping %s — %s: fit_score=%d < min_score=%d (%s)",
                                job.company,
                                job.role_title,
                                fit_score,
                                min_score,
                                fit_reasoning,
                            )
                            low_match = repo.update_application(
                                app_record.application_id,
                                fit_score=fit_score,
                                fit_reasoning=fit_reasoning,
                                status=ApplicationStatus.SKIPPED_LOW_MATCH,
                            )
                            if telemetry is not None:
                                telemetry.publish_application(low_match)
                                _emit(
                                    f"Skipped low match ({fit_score} < {min_score}) for {job.company} — {job.role_title}",
                                    level="warning",
                                    phase="filtering",
                                    company=job.company,
                                    role_title=job.role_title,
                                    linkedin_job_id=job.linkedin_job_id,
                                    application_id=app_record.application_id,
                                )
                            continue

                        assert artifact.pdf_path is not None
                        cv_file_for_apply = artifact.pdf_path
                        logging.info(
                            "Applying to %s — %s (fit_score=%d, dry_run=%s, adapt_cv=True)...",
                            job.company,
                            job.role_title,
                            fit_score,
                            dry_run,
                        )
                        if telemetry is not None:
                            from jobhunter.web.schemas import CurrentJobInfo

                            telemetry.set_phase(
                                "applying",
                                f"Applying to {job.company} — {job.role_title} (fit {fit_score}%)",
                                current_job=CurrentJobInfo(
                                    application_id=app_record.application_id,
                                    linkedin_job_id=job.linkedin_job_id,
                                    company=job.company,
                                    role_title=job.role_title,
                                    location=job.location,
                                    platform=app_record.platform,
                                    fit_score=fit_score,
                                ),
                            )
                            _emit(
                                f"Submitting application to {job.company} — {job.role_title} (fit {fit_score}%)",
                                phase="applying",
                                company=job.company,
                                role_title=job.role_title,
                                linkedin_job_id=job.linkedin_job_id,
                                application_id=app_record.application_id,
                            )

                        upload_task = asyncio.create_task(
                            asyncio.to_thread(uploader.upload_pdf, cv_file_for_apply)
                        )
                        (outcome, ext_url), uploaded = await asyncio.gather(
                            app_executor.apply(
                                search_page=search_page,
                                job=job,
                                cv_pdf_path=cv_file_for_apply,
                                cv_summary_text=parsed_cv.full_text,
                                dry_run=dry_run,
>>>>>>> Stashed changes
                            ),
                        )

                        min_score = settings.min_fit_score

                        # ML Fit Evaluation (Stage 1 Constraints + Laya CPU + optional System-2 Cascade)
                        if min_score > 0 or settings.fit_engine != "gemini":
                            dashboard_state.set_phase(
                                "ML Fit Scoring",
                                f"Evaluating {job.company} via {settings.fit_engine} (Laya CPU)",
                                job=job_meta,
                            )
                            fit_decision = await asyncio.to_thread(
                                fit_engine.score_job,
                                company=job.company,
                                role_title=job.role_title,
                                job_description=job.job_description,
                                cv_text=parsed_cv.full_text,
                            )
<<<<<<< Updated upstream
                            fit_score = fit_decision.fit_score
                            fit_reasoning = fit_decision.reasoning
                            job_meta["fit_score"] = fit_score

                            laya_dump = (
                                {
                                    "available": fit_decision.laya.available,
                                    "apply_prob": fit_decision.laya.apply_prob,
                                    "stack_score_norm": fit_decision.laya.stack_score_norm,
                                    "no_hard_blocker_prob": fit_decision.laya.no_hard_blocker_prob,
                                    "seniority_choice": fit_decision.laya.seniority_choice,
                                    "route": fit_decision.laya.route,
                                }
                                if fit_decision.laya is not None
                                else {}
                            )
                            repo.record_fit_training_sample(
                                linkedin_job_id=job.linkedin_job_id,
                                company=job.company,
                                role_title=job.role_title,
                                source=fit_decision.source,
                                final_score=fit_score,
                                teacher_score=fit_decision.teacher_score,
                                stage1_features_json=json.dumps(fit_decision.stage1.to_feature_dict()),
                                laya_raw_json=json.dumps(laya_dump),
                            )

                            if not fit_decision.eligible or (min_score > 0 and fit_score < min_score):
=======
                            fit_score = score_res.fit_score
                            fit_reasoning = score_res.fit_reasoning
                            stage2_yoe = tailor_svc.evaluate_llm_experience(
                                req_min_years=score_res.required_min_years,
                                req_max_years=score_res.required_max_years,
                                inferred_seniority=score_res.inferred_seniority,
                            )
                            if not stage2_yoe.allowed:
                                yoe_skip = repo.update_application(
                                    app_record.application_id,
                                    fit_score=fit_score,
                                    fit_reasoning=stage2_yoe.reason,
                                    required_yoe_min=stage2_yoe.req_min_years,
                                    required_yoe_max=stage2_yoe.req_max_years,
                                    status=ApplicationStatus.SKIPPED_EXPERIENCE,
                                )
                                if telemetry is not None:
                                    telemetry.publish_application(yoe_skip)
                                    _emit(
                                        f"Experience mismatch ({job.company} — {job.role_title}): {stage2_yoe.reason}",
                                        level="warning",
                                        phase="filtering",
                                        company=job.company,
                                        role_title=job.role_title,
                                        linkedin_job_id=job.linkedin_job_id,
                                        application_id=app_record.application_id,
                                    )
                                continue
                            if fit_score < min_score:
>>>>>>> Stashed changes
                                logging.info(
                                    "Skipping %s — %s: score=%d (min=%d, source=%s) — %s",
                                    job.company,
                                    job.role_title,
                                    fit_score,
                                    min_score,
                                    fit_decision.source,
                                    fit_reasoning,
                                )
                                low_match = repo.update_application(
                                    app_record.application_id,
                                    fit_score=fit_score,
                                    fit_reasoning=fit_reasoning,
                                    status=ApplicationStatus.SKIPPED_LOW_MATCH,
                                )
                                if telemetry is not None:
                                    telemetry.publish_application(low_match)
                                    _emit(
                                        f"Skipped low match ({fit_score} < {min_score}) for {job.company} — {job.role_title}",
                                        level="warning",
                                        phase="filtering",
                                        company=job.company,
                                        role_title=job.role_title,
                                        linkedin_job_id=job.linkedin_job_id,
                                        application_id=app_record.application_id,
                                    )
                                continue
                        else:
                            fit_score = 100
                            fit_reasoning = "Direct mode (MIN_FIT_SCORE=0)"
                            job_meta["fit_score"] = fit_score

<<<<<<< Updated upstream
                        if settings.adapt_cv:
                            dashboard_state.set_phase(
                                "Tailoring CV",
                                f"Adapting CV keywords for {job.company} (Fit {fit_score}/100)",
                                job=job_meta,
=======
                        logging.info(
                            "Applying with Master CV to %s — %s (fit_score=%d, dry_run=%s)...",
                            job.company,
                            job.role_title,
                            fit_score,
                            dry_run,
                        )
                        if telemetry is not None:
                            from jobhunter.web.schemas import CurrentJobInfo

                            telemetry.set_phase(
                                "applying",
                                f"Applying to {job.company} — {job.role_title} (fit {fit_score}%)",
                                current_job=CurrentJobInfo(
                                    application_id=app_record.application_id,
                                    linkedin_job_id=job.linkedin_job_id,
                                    company=job.company,
                                    role_title=job.role_title,
                                    location=job.location,
                                    platform=app_record.platform,
                                    fit_score=fit_score,
                                ),
                            )
                            _emit(
                                f"Submitting application to {job.company} — {job.role_title}",
                                phase="applying",
                                company=job.company,
                                role_title=job.role_title,
                                linkedin_job_id=job.linkedin_job_id,
                                application_id=app_record.application_id,
                            )
                        outcome, ext_url = await app_executor.apply(
                            search_page=search_page,
                            job=job,
                            cv_pdf_path=cv_file_for_apply,
                            cv_summary_text=parsed_cv.full_text,
                            dry_run=dry_run,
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
                            fit_score=fit_score,
                            fit_reasoning=fit_reasoning,
                            tailored_cv_local_path=str(cv_file_for_apply),
                            tailored_cv_drive_url=cv_drive_url,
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
                        if telemetry is not None:
                            telemetry.publish_application(updated)
                            _emit(
                                f"{new_status.value}: {job.company} — {job.role_title} ({elapsed_s:.1f}s)",
                                level="success",
                                phase="applying",
                                company=job.company,
                                role_title=job.role_title,
                                linkedin_job_id=job.linkedin_job_id,
                                application_id=updated.application_id,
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
                            fit_score=fit_score,
                            fit_reasoning=fit_reasoning,
                            tailored_cv_local_path=str(cv_file_for_apply),
                            tailored_cv_drive_url=cv_drive_url,
                            status=ApplicationStatus.ACTION_NEEDED_MANUAL,
                            notes=outcome.blocker_reason,
                        )
                        tracker.sync_application(updated)
                        if telemetry is not None:
                            telemetry.publish_application(updated)
                            _emit(
                                f"Manual action needed for {job.company} — {job.role_title}: {outcome.blocker_reason}",
                                level="warning",
                                phase="applying",
                                company=job.company,
                                role_title=job.role_title,
                                linkedin_job_id=job.linkedin_job_id,
                                application_id=updated.application_id,
                            )
                        if settings.alert_email_to:
                            alerter.send_manual_apply_packet(
                                app=updated,
                                reason=outcome.blocker_reason,
                                drafted_answers=outcome.drafted_answers,
>>>>>>> Stashed changes
                            )
                            logging.info(
                                "Adapting CV keywords for %s — %s (fit_score=%d)...",
                                job.company,
                                job.role_title,
                                fit_score,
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

                            assert artifact.pdf_path is not None
                            cv_file_for_apply = artifact.pdf_path
                            dashboard_state.set_phase(
                                f"Applying ({platform_label})",
                                f"Filling application form & uploading tailored CV for {job.company}",
                                job=job_meta,
                            )
                            logging.info(
                                "Applying to %s — %s (fit_score=%d, dry_run=%s, adapt_cv=True)...",
                                job.company,
                                job.role_title,
                                fit_score,
                                dry_run,
                            )

                            upload_task = asyncio.create_task(
                                asyncio.to_thread(uploader.upload_pdf, cv_file_for_apply)
                            )
                            (outcome, ext_url), uploaded = await asyncio.gather(
                                apply_to_linkedin_job(
                                    page=search_page,
                                    job_url=job.job_url,
                                    company=job.company,
                                    role_title=job.role_title,
                                    cv_pdf_path=cv_file_for_apply,
                                    cv_summary_text=parsed_cv.full_text,
                                    adaptive_agent=adaptive_agent,
                                    ats_router=ats_router,
                                    rate_limiter=rate_limiter,
                                    dry_run=dry_run,
                                    linkedin_job_id=job.linkedin_job_id,
                                ),
                                upload_task,
                            )
                            cv_drive_url = uploaded.web_view_link
                            repo.record_tailored_cv(
                                application_db_id=app_record.id,
                                master_cv_checksum=master_cv.checksum,
                                docx_path=str(artifact.docx_path),
                                pdf_path=str(cv_file_for_apply),
                                drive_file_id=uploaded.file_id,
                                drive_url=cv_drive_url,
                                page_count=artifact.page_count,
                                keywords_added=", ".join(artifact.keywords_emphasized),
                            )
                        else:
                            assert master_cv_apply_path is not None
                            cv_file_for_apply = master_cv_apply_path
                            cv_drive_url = master_cv_drive_url

                            dashboard_state.set_phase(
                                f"Applying ({platform_label})",
                                f"Submitting Master CV application to {job.company}",
                                job=job_meta,
                            )
                            logging.info(
                                "Applying with Master CV to %s — %s (fit_score=%d, dry_run=%s)...",
                                job.company,
                                job.role_title,
                                fit_score,
                                dry_run,
                            )
                            outcome, ext_url = await apply_to_linkedin_job(
                                page=search_page,
                                job_url=job.job_url,
                                company=job.company,
                                role_title=job.role_title,
                                cv_pdf_path=cv_file_for_apply,
                                cv_summary_text=parsed_cv.full_text,
                                adaptive_agent=adaptive_agent,
                                ats_router=ats_router,
                                rate_limiter=rate_limiter,
                                dry_run=dry_run,
                                linkedin_job_id=job.linkedin_job_id,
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
                                fit_score=fit_score,
                                fit_reasoning=fit_reasoning,
                                tailored_cv_local_path=str(cv_file_for_apply),
                                tailored_cv_drive_url=cv_drive_url,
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
                                fit_score=fit_score,
                                fit_reasoning=fit_reasoning,
                                tailored_cv_local_path=str(cv_file_for_apply),
                                tailored_cv_drive_url=cv_drive_url,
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
                    dashboard_state.set_phase(
                        "Scraping LinkedIn",
                        f"Continuing scan on profile '{profile.name}'",
                        profile=profile.name,
                        clear_job=True,
                    )
<<<<<<< Updated upstream

        return applied_count
    finally:
        dashboard_state.set_phase("Idle", "Waiting for next scheduled cycle", clear_job=True)
=======
                    if telemetry is not None:
                        _emit(
                            f"Error processing {job.company} — {job.role_title}: {exc}",
                            level="error",
                            phase="error",
                            company=job.company,
                            role_title=job.role_title,
                            linkedin_job_id=job.linkedin_job_id,
                        )
                    continue

                def _on_cooldown(delay_sec: float, target_at: datetime) -> None:
                    if telemetry is not None:
                        telemetry.set_phase(
                            "cooling_down",
                            f"Cooling down {int(round(delay_sec))}s before next application",
                            clear_job=True,
                        )
                        telemetry.set_countdown(
                            "cooldown",
                            "Next Application Cooldown",
                            delay_sec,
                            target_at=target_at,
                        )

                await rate_limiter.between_applications_pause(
                    on_cooldown=_on_cooldown if telemetry is not None else None
                )
                logging.info("Cooldown complete; scanning for next job...")
                if telemetry is not None:
                    telemetry.clear_countdown()
                    telemetry.set_phase(
                        "searching",
                        f"Scanning '{profile.name}' for next job...",
                        clear_job=True,
                    )

    return applied_count
>>>>>>> Stashed changes


@app.command("apply-once")
def apply_once(
    dry_run: bool | None = typer.Option(
        None,
        "--dry-run/--live",
        help="Override DRY_RUN from .env (defaults to DRY_RUN in .env).",
    ),
    sources: str = typer.Option(
        "",
        "--sources",
        help="Comma-separated sources override (e.g. 'ats_direct,devjob,remoteok').",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable debug logging."),
) -> None:
    """Run one multi-source discovery and Universal UI application cycle."""
    _configure_logging(verbose=verbose)
    settings = Settings()
    settings.ensure_dirs()
    effective_dry_run = settings.dry_run if dry_run is None else dry_run
<<<<<<< Updated upstream
    dashboard_state.configure(mode="apply-once", dry_run=effective_dry_run, adapt_cv=settings.adapt_cv)

    server = None
    if settings.dashboard_enabled:
        repo = Repository(settings.database_url)
        server = start_dashboard_background(
            repo=repo,
            host=settings.dashboard_host,
            port=settings.dashboard_port,
        )

=======
    sources_list = [s.strip().lower() for s in sources.split(",") if s.strip()] or None
>>>>>>> Stashed changes
    console.print(
        f"[cyan]Starting apply cycle (dry_run={effective_dry_run}, adapt_cv={settings.adapt_cv}, "
        f"sources={sources_list or settings.parsed_enabled_sources})...[/cyan]"
    )
    count = asyncio.run(
        _run_apply_cycle(
            settings,
            dry_run_override=effective_dry_run,
            sources_override=sources_list,
        )
    )
<<<<<<< Updated upstream
    try:
        count = asyncio.run(_run_apply_cycle(settings, dry_run_override=effective_dry_run))
        console.print(f"[green]Apply cycle finished.[/green] Completed {count} application(s).")
    finally:
        if server is not None:
            server.stop()
=======
    console.print(f"[green]Apply cycle finished.[/green] Completed {count} application(s).")
>>>>>>> Stashed changes


def _start_supervised_runtime(settings: Settings, *, start_scheduler: bool = True) -> None:
    settings.ensure_dirs()
    repo = Repository(settings.database_url)
    dashboard_state.configure(
        mode="daemon" if start_scheduler else "dashboard",
        dry_run=settings.dry_run,
        adapt_cv=settings.adapt_cv,
        daily_cap=settings.daily_application_cap,
        min_fit_score=settings.min_fit_score,
        apply_interval_minutes=settings.apply_interval_minutes,
        gmail_interval_minutes=settings.gmail_poll_interval_minutes,
        sheet_id=settings.google_sheet_id,
    )

    def _safe_apply_job() -> None:
        if not _apply_lock.acquire(blocking=False):
            logging.info("Skipping apply trigger: an apply cycle is already active.")
            return
        try:
            asyncio.run(_run_apply_cycle(settings))
        finally:
            if start_scheduler:
                dashboard_state.set_schedule_targets(
                    next_apply_epoch=time.time() + settings.apply_interval_minutes * 60
                )
            _apply_lock.release()

    def _safe_gmail_job() -> None:
        if not _gmail_lock.acquire(blocking=False):
            logging.info("Skipping Gmail poll: a poll is already active.")
            return
        try:
            _poll_gmail_once(settings)
        finally:
            if start_scheduler:
                dashboard_state.set_schedule_targets(
                    next_gmail_epoch=time.time() + settings.gmail_poll_interval_minutes * 60
                )
            _gmail_lock.release()

    def _trigger_apply_async() -> bool:
        if _apply_lock.locked():
            return False
        threading.Thread(target=_safe_apply_job, name="manual-apply", daemon=True).start()
        return True

    def _trigger_gmail_async() -> bool:
        if _gmail_lock.locked():
            return False
        threading.Thread(target=_safe_gmail_job, name="manual-gmail", daemon=True).start()
        return True

    dashboard_state.set_triggers(on_apply=_trigger_apply_async, on_gmail=_trigger_gmail_async)

    start_dashboard_background(
        repo=repo,
        host=settings.dashboard_host,
        port=settings.dashboard_port,
    )
    console.print(
        f"[bold green]Live Dashboard UI:[/bold green] http://localhost:{settings.dashboard_port}"
    )

    if not start_scheduler:
        console.print("[cyan]Dashboard running in interactive mode. Press Ctrl+C to stop.[/cyan]")
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            return

    now = time.time()
    dashboard_state.set_schedule_targets(
        next_apply_epoch=now + settings.apply_interval_minutes * 60,
        next_gmail_epoch=now + settings.gmail_poll_interval_minutes * 60,
    )

    scheduler = BlockingScheduler()
    scheduler.add_job(
        _safe_gmail_job,
        "interval",
        minutes=settings.gmail_poll_interval_minutes,
        id="gmail_watcher",
    )
    scheduler.add_job(
        _safe_apply_job,
        "interval",
        minutes=settings.apply_interval_minutes,
        id="apply_cycle",
    )
    console.print(
        f"[green]JobHunter daemon started[/green] "
        f"(Gmail poll every {settings.gmail_poll_interval_minutes}m, "
        f"Apply cycle every {settings.apply_interval_minutes}m, dry_run={settings.dry_run})."
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown(wait=False)
        console.print("[yellow]JobHunter daemon stopped.[/yellow]")


@app.command("serve")
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind host for the dashboard server."),
    port: int = typer.Option(8000, help="Bind port for the dashboard server."),
    scheduler: bool = typer.Option(
        True,
        "--scheduler/--no-scheduler",
        help="Run background apply and Gmail polling cycles while serving the dashboard.",
    ),
    dry_run: bool | None = typer.Option(
        None,
        "--dry-run/--live",
        help="Override DRY_RUN from .env for scheduled apply cycles.",
    ),
) -> None:
    """Start the read-only live React dashboard API & SSE server (with optional scheduler)."""
    import uvicorn

    from jobhunter.web.server import create_app

    _configure_logging()
    settings = Settings()
    settings.ensure_dirs()
    fastapi_app = create_app(
        settings=settings,
        enable_scheduler=scheduler,
        dry_run_override=dry_run,
    )
    console.print(
        f"[green]JobHunter Live Dashboard[/green] -> http://{host}:{port} "
        f"(scheduler={scheduler}, dry_run={settings.dry_run if dry_run is None else dry_run})"
    )
    config = uvicorn.Config(
        fastapi_app,
        host=host,
        port=port,
        log_level="info",
        timeout_graceful_shutdown=2,
    )
    server = uvicorn.Server(config)
    orig_handle_exit = server.handle_exit

    def _handle_exit(sig: int, frame: object) -> None:
        fastapi_app.state.telemetry.close()
        orig_handle_exit(sig, frame)

    server.handle_exit = _handle_exit  # type: ignore[method-assign]
    server.run()


@app.command("dashboard")
def run_dashboard_only(
    port: int | None = typer.Option(None, "--port", "-p", help="Override DASHBOARD_PORT."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable debug logging."),
) -> None:
    """Launch the live HTML/JS Web Dashboard (trigger Apply or Gmail cycles from the browser)."""
    _configure_logging(verbose=verbose)
    settings = Settings()
    if port is not None:
        settings.dashboard_port = port
    _start_supervised_runtime(settings, start_scheduler=False)


@app.command("calibrate-fit")
def calibrate_fit() -> None:
    """Fit Laya temperature scaling & ensemble weights from recorded teacher labels and Gmail outcomes."""
    _configure_logging()
    settings = Settings()
    settings.ensure_dirs()
    repo = Repository(settings.database_url)
    summary = calibrate_from_repository(
        repo=repo,
        output_path=settings.data_dir / "fit_calibration.json",
    )
    console.print(
        f"[green]Calibration complete[/green] ({summary.sample_count} samples, "
        f"{summary.positive_count} positive) -> saved to {summary.output_path}\n"
        f"  Laya temperatures: {summary.laya_temperatures}\n"
        f"  Ensemble weights:  {summary.ensemble_weights}"
    )


@app.command("run-daemon")
def run_daemon(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable debug logging."),
) -> None:
    """Start the continuous scheduler + live Web Dashboard (`http://localhost:8765`)."""
    _configure_logging(verbose=verbose)
    settings = Settings()
    _start_supervised_runtime(settings, start_scheduler=True)


if __name__ == "__main__":
    app()
