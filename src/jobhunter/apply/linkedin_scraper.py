"""LinkedIn job search URL builder, listing scraper, and pre-filter logic."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlencode

from playwright.async_api import Page

from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.config import SearchFilters, SearchProfile

logger = logging.getLogger(__name__)

JOB_ID_RE = re.compile(r"/jobs/view/(\d+)")


@dataclass
class ScrapedJob:
    linkedin_job_id: str
    company: str
    role_title: str
    location: str
    job_url: str
    job_description: str
    is_easy_apply: bool


def build_linkedin_search_url(profile: SearchProfile, start: int = 0) -> str:
    params: dict[str, str] = {
        "keywords": profile.keywords,
        "sortBy": "DD",  # Most recent first
        "start": str(start),
    }
    if profile.location:
        params["location"] = profile.location
    if profile.remote_only:
        params["f_WT"] = "2"
    if profile.easy_apply_only:
        params["f_AL"] = "true"
    if profile.posted_within_seconds > 0:
        params["f_TPR"] = f"r{profile.posted_within_seconds}"
    return f"https://www.linkedin.com/jobs/search/?{urlencode(params)}"


def passes_static_filters(job: ScrapedJob, filters: SearchFilters) -> tuple[bool, str]:
    """Quick zero-cost exclusion check before spending Gemini tokens."""
    company_l = job.company.lower()
    title_l = job.role_title.lower()
    desc_l = job.job_description.lower()

    for blocked in filters.company_blacklist:
        if blocked.lower() in company_l:
            return False, f"Company blacklisted: {blocked}"
    for kw in filters.title_exclude_keywords:
        if kw.lower() in title_l:
            return False, f"Title excluded keyword: {kw}"
    for kw in filters.description_exclude_keywords:
        if kw.lower() in desc_l:
            return False, f"Description excluded keyword: {kw}"
    return True, ""


async def scrape_profile_jobs(
    page: Page,
    profile: SearchProfile,
    rate_limiter: RateLimiter,
) -> list[ScrapedJob]:
    """Scrape LinkedIn job listings and descriptions for a single search profile."""
    discovered: dict[str, ScrapedJob] = {}

    for page_idx in range(profile.max_pages):
        url = build_linkedin_search_url(profile, start=page_idx * 25)
        logger.info("Scraping LinkedIn search '%s' page %d", profile.name, page_idx + 1)
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await rate_limiter.human_pause()

        if any(m in page.url.lower() for m in ("/checkpoint", "/login", "authwall")):
            rate_limiter.trip(f"LinkedIn redirected to auth/checkpoint: {page.url}")
            break

        cards = page.locator("li[data-occludable-job-id], div.job-card-container")
        count = await cards.count()
        if count == 0:
            break

        for i in range(count):
            card = cards.nth(i)
            try:
                job_id = await card.get_attribute("data-occludable-job-id") or ""
                if not job_id:
                    link = card.locator("a[href*='/jobs/view/']").first
                    href = await link.get_attribute("href") or ""
                    match = JOB_ID_RE.search(href)
                    job_id = match.group(1) if match else ""
                if not job_id or job_id in discovered:
                    continue

                await card.scroll_into_view_if_needed()
                await card.click()
                await rate_limiter.human_pause()

                title = (
                    await page.locator(
                        "h1.t-24, h1.job-details-jobs-unified-top-card__job-title"
                    )
                    .first.inner_text()
                ).strip()
                company = (
                    await page.locator(
                        "div.job-details-jobs-unified-top-card__company-name, "
                        "a.job-details-jobs-unified-top-card__company-name"
                    )
                    .first.inner_text()
                ).strip()
                location = ""
                loc_el = page.locator(
                    "div.job-details-jobs-unified-top-card__primary-description-container"
                ).first
                if await loc_el.count():
                    location = (await loc_el.inner_text()).split("·")[0].strip()

                desc_el = page.locator("#job-details, div.jobs-description__content").first
                description = (await desc_el.inner_text()).strip() if await desc_el.count() else ""

                easy_btn = page.locator("button.jobs-apply-button:has-text('Easy Apply')")
                is_easy = (await easy_btn.count()) > 0

                discovered[job_id] = ScrapedJob(
                    linkedin_job_id=job_id,
                    company=company,
                    role_title=title,
                    location=location,
                    job_url=f"https://www.linkedin.com/jobs/view/{job_id}/",
                    job_description=description,
                    is_easy_apply=is_easy,
                )
            except Exception as exc:
                logger.debug("Skipping card %d due to extraction error: %s", i, exc)
                continue

    return list(discovered.values())
