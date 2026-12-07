"""LinkedIn Easy Apply modal handler and external-tab handoff."""

from __future__ import annotations

import logging
from pathlib import Path

from playwright.async_api import Page

from jobhunter.apply.adaptive_agent import AdaptiveDOMFormAgent, ApplyOutcome
from jobhunter.apply.ats_router import ExternalATSRouter
from jobhunter.apply.rate_limiter import RateLimiter

logger = logging.getLogger(__name__)


async def apply_to_linkedin_job(
    *,
    page: Page,
    job_url: str,
    company: str,
    role_title: str,
    cv_pdf_path: Path,
    cv_summary_text: str,
    adaptive_agent: AdaptiveDOMFormAgent,
    ats_router: ExternalATSRouter,
    rate_limiter: RateLimiter,
    dry_run: bool = True,
) -> tuple[ApplyOutcome, str]:
    """Open a LinkedIn job page and apply via Easy Apply modal or newly opened external ATS tab.

    Returns (ApplyOutcome, external_url_if_any).
    """
    await page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
    await rate_limiter.human_pause()

    apply_btn = page.locator("button.jobs-apply-button").first
    if await apply_btn.count() == 0:
        return (
            ApplyOutcome(
                success=False,
                dry_run=dry_run,
                platform="LinkedIn",
                blocker_reason="Apply button not found (job may be closed or already applied).",
            ),
            "",
        )

    btn_text = (await apply_btn.inner_text()).strip().lower()
    is_easy_apply = "easy apply" in btn_text

    if is_easy_apply:
        await apply_btn.click()
        await rate_limiter.human_pause()
        outcome = await adaptive_agent.apply(
            page=page,
            company=company,
            role_title=role_title,
            cv_pdf_path=cv_pdf_path,
            cv_summary_text=cv_summary_text,
            dry_run=dry_run,
            platform_name="LinkedIn Easy Apply",
        )
        return outcome, ""

    # External Apply: clicking opens a new tab/page on the company's ATS
    context = page.context
    try:
        async with context.expect_page(timeout=15000) as new_page_info:
            await apply_btn.click()
        ext_page = await new_page_info.value
        await ext_page.wait_for_load_state("domcontentloaded", timeout=25000)
        await rate_limiter.human_pause()
        ext_url = ext_page.url
        try:
            outcome = await ats_router.apply_external(
                page=ext_page,
                company=company,
                role_title=role_title,
                cv_pdf_path=cv_pdf_path,
                cv_summary_text=cv_summary_text,
                dry_run=dry_run,
            )
            return outcome, ext_url
        finally:
            await ext_page.close()
    except Exception as exc:
        logger.warning("External Apply tab handling failed for %s: %s", company, exc)
        return (
            ApplyOutcome(
                success=False,
                dry_run=dry_run,
                platform="External ATS",
                blocker_reason=f"Could not open or complete external apply page: {exc}",
            ),
            "",
        )
