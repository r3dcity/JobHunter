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


CARD_SELECTOR = (
    "li[data-occludable-job-id], "
    "div[data-job-id], "
    "div.job-card-container, "
    "li.scaffold-layout__list-item:has(a[href*='/jobs/view/'])"
)


async def _first_text(page: Page, selectors: list[str]) -> str:
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            if await loc.count() > 0:
                txt = (await loc.inner_text(timeout=3000)).strip()
                if txt:
                    return txt
        except Exception:
            continue
    return ""


async def scrape_profile_jobs(
    page: Page,
    profile: SearchProfile,
    rate_limiter: RateLimiter,
    screenshot_dir: object | None = None,
) -> list[ScrapedJob]:
    """Scrape LinkedIn job listings and descriptions for a single search profile."""
    discovered: dict[str, ScrapedJob] = {}

    for page_idx in range(profile.max_pages):
        url = build_linkedin_search_url(profile, start=page_idx * 25)
        logger.info("Scraping LinkedIn search '%s' page %d (%s)", profile.name, page_idx + 1, url)
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)

        # Wait for LinkedIn's SPA to render job cards
        try:
            await page.wait_for_selector(CARD_SELECTOR, timeout=15000)
        except Exception:
            pass
        await rate_limiter.human_pause()

        if any(m in page.url.lower() for m in ("/checkpoint", "/login", "authwall")):
            rate_limiter.trip(f"LinkedIn redirected to auth/checkpoint: {page.url}")
            break

        cards = page.locator(CARD_SELECTOR)
        count = await cards.count()

        # Fallback: extract job links directly if card containers changed class names
        if count == 0:
            cards = page.locator("a[href*='/jobs/view/']")
            count = await cards.count()

        logger.info("Found %d job card(s) on '%s' page %d", count, profile.name, page_idx + 1)
        if count == 0:
            title_txt = await page.title()
            logger.warning(
                "0 cards found on '%s' (url=%s, title=%s). "
                "Check if LinkedIn returned no matching jobs or requires re-login.",
                profile.name,
                page.url,
                title_txt,
            )
            if screenshot_dir is not None:
                try:
                    safe_name = re.sub(r"[^A-Za-z0-9]+", "_", profile.name).strip("_")[:30]
                    shot_path = f"{screenshot_dir}/debug_zero_cards_{safe_name}.png"
                    await page.screenshot(path=shot_path, full_page=False)
                    logger.warning("Saved debug screenshot to %s", shot_path)
                except Exception:
                    pass
            break

        for i in range(count):
            card = cards.nth(i)
            try:
                job_id = (
                    await card.get_attribute("data-occludable-job-id")
                    or await card.get_attribute("data-job-id")
                    or ""
                )
                if not job_id:
                    href = await card.get_attribute("href") or ""
                    if not href:
                        link = card.locator("a[href*='/jobs/view/']").first
                        if await link.count() > 0:
                            href = await link.get_attribute("href") or ""
                    match = JOB_ID_RE.search(href)
                    job_id = match.group(1) if match else ""
                if not job_id or job_id in discovered:
                    continue

                await card.scroll_into_view_if_needed()
                await card.click()
                await rate_limiter.human_pause()

                title = await _first_text(
                    page,
                    [
                        "h1.t-24",
                        "h1.job-details-jobs-unified-top-card__job-title",
                        ".job-details-jobs-unified-top-card__job-title h1",
                        ".job-details-jobs-unified-top-card__job-title",
                        "main h1",
                    ],
                )
                company = await _first_text(
                    page,
                    [
                        "div.job-details-jobs-unified-top-card__company-name a",
                        "div.job-details-jobs-unified-top-card__company-name",
                        "a.job-details-jobs-unified-top-card__company-name",
                        ".jobs-unified-top-card__company-name",
                    ],
                )
                loc_raw = await _first_text(
                    page,
                    [
                        "div.job-details-jobs-unified-top-card__primary-description-container",
                        ".job-details-jobs-unified-top-card__tertiary-description-container",
                    ],
                )
                location = loc_raw.split("·")[0].strip() if loc_raw else ""

                description = await _first_text(
                    page,
                    [
                        "#job-details",
                        "div.jobs-description__content",
                        "article.jobs-description__container",
                    ],
                )

                if not title or not company:
                    logger.debug(
                        "Skipping job %s: missing title/company (title=%r, company=%r)",
                        job_id,
                        title,
                        company,
                    )
                    continue

                easy_btn = page.locator(
                    "button.jobs-apply-button:has-text('Easy Apply'), "
                    "button[aria-label*='Easy Apply']"
                )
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
                logger.info(
                    "Discovered job %s: %s — %s (easy_apply=%s)",
                    job_id,
                    company,
                    title,
                    is_easy,
                )
            except Exception as exc:
                logger.debug("Skipping card %d due to extraction error: %s", i, exc)
                continue

    logger.info("Extracted %d unique job(s) from profile '%s'", len(discovered), profile.name)
    return list(discovered.values())
