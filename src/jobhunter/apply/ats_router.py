"""Routes job applications across LinkedIn Easy Apply, Layer 0 Navigator, Tier 1 adapters, Tier 2/3 Universal UI Agent, and Manual Fallback."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from playwright.async_api import Page

from jobhunter.apply.adaptive_agent import AdaptiveDOMFormAgent, ApplyOutcome, detect_human_blocker
from jobhunter.apply.ats_adapters import detect_ats_platform, prefill_known_ats_fields
from jobhunter.apply.universal_ui.page_navigator import navigate_to_application_form
from jobhunter.config import CandidateKB

if TYPE_CHECKING:
    from jobhunter.apply.rate_limiter import RateLimiter
    from jobhunter.scrapers.base import DiscoveredJob

logger = logging.getLogger(__name__)


class ExternalATSRouter:
    """Handles any external application page (from LinkedIn or directly scraped from any website)."""

    def __init__(self, *, candidate_kb: CandidateKB, adaptive_agent: AdaptiveDOMFormAgent) -> None:
        self.candidate_kb = candidate_kb
        self.adaptive_agent = adaptive_agent

    async def apply_external(
        self,
        *,
        page: Page,
        company: str,
        role_title: str,
        cv_pdf_path: Path,
        cv_summary_text: str,
        dry_run: bool = True,
    ) -> ApplyOutcome:
        # Immediately check for CAPTCHAs or account/OTP walls before interacting
        blocker = await detect_human_blocker(page)
        if blocker:
            return ApplyOutcome(
                success=False,
                dry_run=dry_run,
                platform=detect_ats_platform(page.url),
                blocker_reason=blocker,
            )

        # Layer 0: Dismiss cookie banners and navigate from Job Description landing page -> Apply form
        active_page = await navigate_to_application_form(page)
        opened_extra_tab = active_page is not page
        try:
            platform = detect_ats_platform(active_page.url)
            logger.info("Routing external tab (%s) -> platform=%s", active_page.url, platform)

            blocker = await detect_human_blocker(active_page)
            if blocker:
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform,
                    blocker_reason=blocker,
                )

            # Tier 1: Zero-LLM deterministic prefill for known ATS platforms (main frame + iframes)
            prefilled = await prefill_known_ats_fields(
                page=active_page,
                platform=platform,
                kb=self.candidate_kb,
                cv_pdf_path=cv_pdf_path,
            )

            # Tier 2 + Layer 1-3: Hybrid Multi-Frame DOM + Custom Widgets + Vision SoM fallback
            outcome = await self.adaptive_agent.apply(
                page=active_page,
                company=company,
                role_title=role_title,
                cv_pdf_path=cv_pdf_path,
                cv_summary_text=cv_summary_text,
                dry_run=dry_run,
                platform_name=platform,
            )
            merged_answers = {**prefilled, **outcome.drafted_answers}
            outcome.drafted_answers = merged_answers
            return outcome
        finally:
            if opened_extra_tab:
                try:
                    await active_page.close()
                except Exception:
                    pass


class UniversalApplicationExecutor:
    """Source-agnostic application executor handling LinkedIn and any external job board/ATS URL."""

    def __init__(
        self,
        *,
        adaptive_agent: AdaptiveDOMFormAgent,
        ats_router: ExternalATSRouter,
        rate_limiter: RateLimiter,
    ) -> None:
        self.adaptive_agent = adaptive_agent
        self.ats_router = ats_router
        self.rate_limiter = rate_limiter

    async def apply(
        self,
        *,
        search_page: Page,
        job: DiscoveredJob,
        cv_pdf_path: Path,
        cv_summary_text: str,
        dry_run: bool = True,
    ) -> tuple[ApplyOutcome, str]:
        if job.source == "linkedin":
            from jobhunter.apply.easy_apply import apply_to_linkedin_job

            return await apply_to_linkedin_job(
                page=search_page,
                job_url=job.job_url,
                company=job.company,
                role_title=job.role_title,
                cv_pdf_path=cv_pdf_path,
                cv_summary_text=cv_summary_text,
                adaptive_agent=self.adaptive_agent,
                ats_router=self.ats_router,
                rate_limiter=self.rate_limiter,
                dry_run=dry_run,
                linkedin_job_id=job.source_job_id,
            )

        target_url = job.effective_apply_url
        tab = await search_page.context.new_page()
        try:
            await tab.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            await self.rate_limiter.step_pause()
            ext_url = tab.url
            outcome = await self.ats_router.apply_external(
                page=tab,
                company=job.company,
                role_title=job.role_title,
                cv_pdf_path=cv_pdf_path,
                cv_summary_text=cv_summary_text,
                dry_run=dry_run,
            )
            return outcome, ext_url
        except Exception as exc:
            logger.warning(
                "Universal apply failed for %s (%s): %s", job.company, target_url, exc
            )
            return (
                ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=detect_ats_platform(target_url),
                    blocker_reason=f"Could not open or complete application page: {exc}",
                ),
                target_url,
            )
        finally:
            try:
                await tab.close()
            except Exception:
                pass
