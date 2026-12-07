"""LinkedIn scraper adapter exposing existing LinkedIn Playwright scraper as a JobScraper."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from playwright.async_api import Page

from jobhunter.apply.linkedin_scraper import iter_profile_jobs
from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.config import SearchProfile
from jobhunter.scrapers.base import DiscoveredJob


class LinkedInJobScraper:
    source_name = "linkedin"

    def __init__(
        self,
        *,
        page: Page,
        rate_limiter: RateLimiter,
        screenshot_dir: Path | str | None = None,
    ) -> None:
        self.page = page
        self.rate_limiter = rate_limiter
        self.screenshot_dir = screenshot_dir

    async def iter_jobs(
        self,
        profile: SearchProfile,
        *,
        skip_ids: set[str] | None = None,
    ) -> AsyncIterator[DiscoveredJob]:
        async for job in iter_profile_jobs(
            self.page,
            profile,
            self.rate_limiter,
            screenshot_dir=self.screenshot_dir,
            skip_job_ids=skip_ids,
        ):
            yield DiscoveredJob(
                source="linkedin",
                source_job_id=job.linkedin_job_id,
                company=job.company,
                role_title=job.role_title,
                location=job.location,
                job_url=job.job_url,
                apply_url="",
                job_description=job.job_description,
                is_easy_apply=job.is_easy_apply,
                priority=85,
            )
