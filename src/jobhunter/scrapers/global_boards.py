"""Global & EU tech job board scrapers (RemoteOK, WeWorkRemotely, Indeed, Glassdoor, Wellfound)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus, urljoin

import httpx
from playwright.async_api import BrowserContext

from jobhunter.config import SearchProfile
from jobhunter.scrapers.ats_feeds import DEFAULT_HTTP_HEADERS
from jobhunter.scrapers.base import DiscoveredJob, matches_profile_query, strip_html
from jobhunter.scrapers.cee_boards import _AnchorExtractor

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# RemoteOK
# ---------------------------------------------------------------------------


def parse_remoteok_payload(
    payload: list[dict[str, Any]], *, max_age_seconds: int = 0
) -> list[DiscoveredJob]:
    now_ts = datetime.now(timezone.utc).timestamp()
    jobs: list[DiscoveredJob] = []
    for item in payload or []:
        if not isinstance(item, dict) or not item.get("position"):
            continue
        epoch = item.get("epoch")
        if max_age_seconds > 0 and isinstance(epoch, (int, float)):
            if (now_ts - float(epoch)) > max_age_seconds:
                continue
        job_id = str(item.get("id") or item.get("slug") or "").strip()
        company = str(item.get("company") or "").strip()
        title = str(item.get("position") or "").strip()
        url = str(item.get("url") or "").strip()
        apply_url = str(item.get("apply_url") or url).strip()
        if not job_id or not company or not title or not url:
            continue
        location = str(item.get("location") or "Remote").strip() or "Remote"
        if "remote" not in location.lower():
            location = f"{location} (Remote)"
        tags = item.get("tags") or []
        desc = strip_html(str(item.get("description") or ""))
        if isinstance(tags, list) and tags:
            desc = f"Tags: {', '.join(str(t) for t in tags)}\n{desc}".strip()
        jobs.append(
            DiscoveredJob(
                source="remoteok",
                source_job_id=job_id,
                company=company,
                role_title=title,
                location=location,
                job_url=url,
                apply_url=apply_url,
                job_description=desc,
                priority=70,
            )
        )
    return jobs


class RemoteOKScraper:
    source_name = "remoteok"

    def __init__(self, timeout_sec: float = 15.0) -> None:
        self.timeout_sec = timeout_sec

    async def iter_jobs(
        self,
        profile: SearchProfile,
        *,
        skip_ids: set[str] | None = None,
    ) -> AsyncIterator[DiscoveredJob]:
        known = skip_ids or set()
        async with httpx.AsyncClient(headers=DEFAULT_HTTP_HEADERS, timeout=self.timeout_sec) as client:
            try:
                resp = await client.get("https://remoteok.com/api")
                if resp.status_code != 200 or not isinstance(resp.json(), list):
                    return
                jobs = parse_remoteok_payload(
                    resp.json(), max_age_seconds=profile.posted_within_seconds
                )
            except Exception as exc:
                logger.debug("RemoteOK fetch failed: %s", exc)
                return

            for job in jobs:
                if job.source_job_id in known or job.linkedin_job_id in known:
                    continue
                if not matches_profile_query(
                    role_title=job.role_title,
                    job_description=job.job_description,
                    location=job.location,
                    profile=profile,
                ):
                    continue
                yield job


# ---------------------------------------------------------------------------
# WeWorkRemotely (RSS)
# ---------------------------------------------------------------------------

WWR_RSS_FEEDS = (
    "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss",
    "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
    "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
)


def parse_wwr_rss(xml_text: str) -> list[DiscoveredJob]:
    jobs: list[DiscoveredJob] = []
    if not xml_text:
        return jobs
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return jobs

    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = strip_html(item.findtext("description") or "")
        region = (item.findtext("region") or "Remote").strip()
        if not raw_title or not link:
            continue

        if ":" in raw_title:
            company, role_title = [p.strip() for p in raw_title.split(":", 1)]
        else:
            company, role_title = "Unknown Company", raw_title

        job_id = hashlib.sha256(link.encode("utf-8")).hexdigest()[:16]
        location = f"{region} (Remote)" if "remote" not in region.lower() else region
        jobs.append(
            DiscoveredJob(
                source="weworkremotely",
                source_job_id=job_id,
                company=company,
                role_title=role_title,
                location=location,
                job_url=link,
                apply_url=link,
                job_description=desc,
                priority=70,
            )
        )
    return jobs


class WeWorkRemotelyScraper:
    source_name = "weworkremotely"

    def __init__(self, timeout_sec: float = 15.0) -> None:
        self.timeout_sec = timeout_sec

    async def iter_jobs(
        self,
        profile: SearchProfile,
        *,
        skip_ids: set[str] | None = None,
    ) -> AsyncIterator[DiscoveredJob]:
        known = skip_ids or set()
        seen_local: set[str] = set()
        async with httpx.AsyncClient(headers=DEFAULT_HTTP_HEADERS, timeout=self.timeout_sec) as client:
            for feed_url in WWR_RSS_FEEDS:
                try:
                    resp = await client.get(feed_url, follow_redirects=True)
                    if resp.status_code != 200:
                        continue
                    for job in parse_wwr_rss(resp.text):
                        if (
                            job.source_job_id in known
                            or job.linkedin_job_id in known
                            or job.source_job_id in seen_local
                        ):
                            continue
                        seen_local.add(job.source_job_id)
                        if not matches_profile_query(
                            role_title=job.role_title,
                            job_description=job.job_description,
                            location=job.location,
                            profile=profile,
                        ):
                            continue
                        yield job
                except Exception as exc:
                    logger.debug("WeWorkRemotely RSS fetch failed (%s): %s", feed_url, exc)


# ---------------------------------------------------------------------------
# Indeed & Glassdoor (via optional python-jobspy)
# ---------------------------------------------------------------------------


def _infer_indeed_country(location: str) -> str:
    loc_l = (location or "").lower()
    country_map = {
        "romania": "Romania",
        "germany": "Germany",
        "netherlands": "Netherlands",
        "uk": "UK",
        "united kingdom": "UK",
        "france": "France",
        "spain": "Spain",
        "poland": "Poland",
        "italy": "Italy",
        "austria": "Austria",
        "ireland": "Ireland",
        "united states": "USA",
        "usa": "USA",
    }
    for key, val in country_map.items():
        if key in loc_l:
            return val
    return "Romania"


class JobSpyBoardScraper:
    """Adapter around optional `python-jobspy` for Indeed and Glassdoor."""

    def __init__(self, site_name: str = "indeed", results_wanted: int = 25) -> None:
        self.source_name = site_name.strip().lower()
        self.results_wanted = results_wanted

    async def iter_jobs(
        self,
        profile: SearchProfile,
        *,
        skip_ids: set[str] | None = None,
    ) -> AsyncIterator[DiscoveredJob]:
        known = skip_ids or set()
        try:
            from jobspy import scrape_jobs  # type: ignore[import-not-found]
        except ImportError:
            logger.debug(
                "Skipping '%s' scraper: optional package `python-jobspy` is not installed "
                "(install with `pip install -e .[jobspy]`).",
                self.source_name,
            )
            return

        hours_old = max(24, int(profile.posted_within_seconds // 3600)) if profile.posted_within_seconds else 168
        country = _infer_indeed_country(profile.location)

        try:
            df = await asyncio.to_thread(
                scrape_jobs,
                site_name=[self.source_name],
                search_term=profile.keywords,
                location=profile.location or "Remote",
                results_wanted=self.results_wanted,
                hours_old=hours_old,
                is_remote=profile.remote_only,
                country_indeed=country,
            )
        except Exception as exc:
            logger.warning("JobSpy scrape failed for %s: %s", self.source_name, exc)
            return

        if df is None or getattr(df, "empty", True):
            return

        for row in df.to_dict(orient="records"):
            title = str(row.get("title") or "").strip()
            company = str(row.get("company") or "").strip()
            job_url = str(row.get("job_url") or "").strip()
            direct_url = str(row.get("job_url_direct") or "").strip()
            if direct_url.lower() == "nan":
                direct_url = ""
            if not title or not company or not job_url:
                continue
            job_id = str(row.get("id") or hashlib.sha256(job_url.encode("utf-8")).hexdigest()[:16])
            if job_id in known or f"{self.source_name}-{job_id}" in known:
                continue
            location = str(row.get("location") or profile.location or "").strip()
            desc = str(row.get("description") or "").strip()
            if desc.lower() == "nan":
                desc = ""
            yield DiscoveredJob(
                source=self.source_name,
                source_job_id=job_id,
                company=company,
                role_title=title,
                location=location,
                job_url=job_url,
                apply_url=direct_url or job_url,
                job_description=desc,
                priority=55 if self.source_name == "indeed" else 50,
            )


# ---------------------------------------------------------------------------
# Wellfound (Playwright)
# ---------------------------------------------------------------------------


class WellfoundScraper:
    source_name = "wellfound"

    def __init__(self, *, browser_context: BrowserContext | None = None) -> None:
        self.browser_context = browser_context

    async def iter_jobs(
        self,
        profile: SearchProfile,
        *,
        skip_ids: set[str] | None = None,
    ) -> AsyncIterator[DiscoveredJob]:
        if self.browser_context is None:
            return
        known = skip_ids or set()
        slug = quote_plus(profile.keywords.lower().replace(" ", "-"))
        url = f"https://wellfound.com/role/r/{slug}"
        page = await self.browser_context.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(1.5)
            html = await page.content()
        except Exception as exc:
            logger.debug("Wellfound scrape failed: %s", exc)
            return
        finally:
            await page.close()

        parser = _AnchorExtractor()
        parser.feed(html)
        seen_urls: set[str] = set()
        for href, title in parser.anchors:
            if "/jobs/" not in href:
                continue
            full_url = urljoin("https://wellfound.com", href).split("?")[0]
            if full_url in seen_urls or not title or len(title) < 3:
                continue
            seen_urls.add(full_url)
            company = "Startup"
            job_id = hashlib.sha256(full_url.encode("utf-8")).hexdigest()[:16]
            if job_id in known or f"wellfound-{job_id}" in known:
                continue
            yield DiscoveredJob(
                source="wellfound",
                source_job_id=job_id,
                company=company,
                role_title=title,
                location="Remote" if profile.remote_only else (profile.location or "Global"),
                job_url=full_url,
                apply_url=full_url,
                job_description=title,
                priority=65,
            )
