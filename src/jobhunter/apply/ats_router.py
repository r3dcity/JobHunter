"""Routes external job application tabs across Tier 1 adapters, Tier 2 Gemini DOM Agent, and Tier 3 Fallback."""

from __future__ import annotations

import logging
from pathlib import Path

from playwright.async_api import Page

from jobhunter.apply.adaptive_agent import AdaptiveDOMFormAgent, ApplyOutcome, detect_human_blocker
from jobhunter.apply.ats_adapters import detect_ats_platform, prefill_known_ats_fields
from jobhunter.config import CandidateKB

logger = logging.getLogger(__name__)


class ExternalATSRouter:
    """Handles any external application tab opened from LinkedIn."""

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
        platform = detect_ats_platform(page.url)
        logger.info("Routing external tab (%s) -> platform=%s", page.url, platform)

        # Immediately check for CAPTCHAs or account/OTP walls before interacting
        blocker = await detect_human_blocker(page)
        if blocker:
            return ApplyOutcome(
                success=False,
                dry_run=dry_run,
                platform=platform,
                blocker_reason=blocker,
            )

        # Tier 1: Zero-LLM deterministic prefill for known ATS platforms
        prefilled = await prefill_known_ats_fields(
            page=page,
            platform=platform,
            kb=self.candidate_kb,
            cv_pdf_path=cv_pdf_path,
        )

        # Tier 2: Gemini Adaptive DOM Agent completes remaining custom questions & submits
        outcome = await self.adaptive_agent.apply(
            page=page,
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
