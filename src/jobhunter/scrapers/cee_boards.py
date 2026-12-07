"""Romanian & CEE tech job board scrapers (DevJob.ro, NoFluffJobs, JustJoin.it, eJobs.ro, BestJobs.eu)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import AsyncIterator
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote_plus, urljoin

import httpx
from playwright.async_api import BrowserContext

from jobhunter.config import SearchProfile
from jobhunter.scrapers.ats_feeds import DEFAULT_HTTP_HEADERS
from jobhunter.scrapers.base import DiscoveredJob, matches_profile_query, strip_html

logger = logging.getLogger(__name__)


def _stable_id(prefix: str, url: str) -> str:
    return f"{prefix}_{hashlib.sha256(url.encode('utf-8')).hexdigest()[:16]}"


# ---------------------------------------------------------------------------
# DevJob.ro
# ---------------------------------------------------------------------------


def parse_devjob_payload(payload: Any) -> list[DiscoveredJob]:
    items = payload if isinstance(payload, list) else (payload.get("jobs") or payload.get("data") or [])
    jobs: list[DiscoveredJob] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("name") or item.get("title") or "").strip()
        company = str(item.get("company") or item.get("companyName") or "").strip()
        slug = str(item.get("jobUrl") or item.get("slug") or item.get("url") or "").strip()
        if not title or not company or not slug:
            continue
        url = slug if slug.startswith("http") else f"https://devjob.ro/jobs/{slug.lstrip('/')}"
        apply_url = str(item.get("redirectJobUrl") or item.get("applyUrl") or url).strip()
        city = str(item.get("city") or item.get("location") or "Romania").strip()
        if item.get("workplace") == "remote" and "remote" not in city.lower():
            city = f"{city} (Remote)"
        seniority = str(item.get("expLevel") or item.get("seniority") or "").strip()
        desc = strip_html(str(item.get("description") or item.get("requirements") or ""))
        tags = item.get("technologies") or item.get("tags") or []
        if isinstance(tags, list) and tags:
            tag_str = ", ".join(str(t.get("name") if isinstance(t, dict) else t) for t in tags)
            desc = f"Technologies: {tag_str}\n{desc}".strip()
        job_id = str(item.get("id") or _stable_id("dj", url))
        jobs.append(
            DiscoveredJob(
                source="devjob",
                source_job_id=job_id,
                company=company,
                role_title=title,
                location=city,
                job_url=url,
                apply_url=apply_url,
                job_description=desc,
                stated_seniority=seniority,
                priority=75,
            )
        )
    return jobs


class DevJobScraper:
    source_name = "devjob"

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
                resp = await client.get("https://devjob.ro/api/jobsLight")
                if resp.status_code != 200:
                    resp = await client.get("https://devjob.ro/api/jobs")
                if resp.status_code != 200:
                    return
                jobs = parse_devjob_payload(resp.json())
            except Exception as exc:
                logger.debug("DevJob.ro fetch failed: %s", exc)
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
# NoFluffJobs
# ---------------------------------------------------------------------------


def parse_nofluffjobs_payload(payload: dict[str, Any]) -> list[DiscoveredJob]:
    jobs: list[DiscoveredJob] = []
    for item in payload.get("postings") or []:
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        company = str(item.get("name") or item.get("company") or "").strip()
        url_slug = str(item.get("url") or job_id).strip()
        if not job_id or not title or not company:
            continue
        url = (
            url_slug
            if url_slug.startswith("http")
            else f"https://nofluffjobs.com/job/{url_slug.lstrip('/')}"
        )
        loc = item.get("location") or {}
        places = loc.get("places") or [] if isinstance(loc, dict) else []
        city = ""
        if places and isinstance(places[0], dict):
            city = str(places[0].get("city") or "")
        if isinstance(loc, dict) and loc.get("fullyRemote"):
            city = f"{city} (Remote)".strip() if city else "Remote (EU)"
        seniority_list = item.get("seniority") or []
        seniority = (
            ", ".join(str(s) for s in seniority_list)
            if isinstance(seniority_list, list)
            else str(seniority_list)
        )
        techs = item.get("tiles", {}).get("values", []) if isinstance(item.get("tiles"), dict) else []
        tech_names = [
            str(t.get("value") or "")
            for t in techs
            if isinstance(t, dict) and t.get("value")
        ]
        desc = f"Seniority: {seniority}\nTech stack: {', '.join(tech_names)}".strip()
        jobs.append(
            DiscoveredJob(
                source="nofluffjobs",
                source_job_id=job_id,
                company=company,
                role_title=title,
                location=city or "European Union",
                job_url=url,
                apply_url=url,
                job_description=desc,
                stated_seniority=seniority,
                priority=75,
            )
        )
    return jobs


class NoFluffJobsScraper:
    source_name = "nofluffjobs"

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
                resp = await client.post(
                    "https://nofluffjobs.com/api/search/posting?region=eu",
                    json={"rawSearch": profile.keywords},
                )
                if resp.status_code != 200:
                    return
                jobs = parse_nofluffjobs_payload(resp.json())
            except Exception as exc:
                logger.debug("NoFluffJobs fetch failed: %s", exc)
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
# JustJoin.it
# ---------------------------------------------------------------------------


def parse_justjoinit_payload(payload: Any) -> list[DiscoveredJob]:
    items = payload if isinstance(payload, list) else (payload.get("data") or [])
    jobs: list[DiscoveredJob] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        slug = str(item.get("slug") or item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        company = str(item.get("companyName") or item.get("company_name") or "").strip()
        if not slug or not title or not company:
            continue
        url = f"https://justjoin.it/job-offer/{slug}"
        city = str(item.get("city") or "Europe").strip()
        workplace = str(item.get("workplaceType") or item.get("workplace_type") or "").lower()
        if workplace == "remote" and "remote" not in city.lower():
            city = f"{city} (Remote)"
        seniority = str(item.get("experienceLevel") or item.get("experience_level") or "").strip()
        skills = item.get("requiredSkills") or item.get("skills") or []
        skill_names = [
            str(s.get("name") if isinstance(s, dict) else s)
            for s in skills
            if s
        ]
        desc = f"Seniority: {seniority}\nSkills: {', '.join(skill_names)}".strip()
        jobs.append(
            DiscoveredJob(
                source="justjoinit",
                source_job_id=slug,
                company=company,
                role_title=title,
                location=city,
                job_url=url,
                apply_url=url,
                job_description=desc,
                stated_seniority=seniority,
                priority=75,
            )
        )
    return jobs


class JustJoinItScraper:
    source_name = "justjoinit"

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
                resp = await client.get(
                    "https://api.justjoin.it/v2/user-panel/offers",
                    params={"keywords": profile.keywords, "page": 1, "perPage": 40},
                    headers={**DEFAULT_HTTP_HEADERS, "Version": "2"},
                )
                if resp.status_code != 200:
                    return
                jobs = parse_justjoinit_payload(resp.json())
            except Exception as exc:
                logger.debug("JustJoin.it fetch failed: %s", exc)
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
# eJobs.ro & BestJobs.eu (HTML + Playwright fallback)
# ---------------------------------------------------------------------------


class _AnchorExtractor(HTMLParser):
    """Lightweight stdlib HTML anchor extractor requiring zero third-party parsers."""

    def __init__(self) -> None:
        super().__init__()
        self.anchors: list[tuple[str, str]] = []
        self._current_href: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            attr_map = dict(attrs)
            href = (attr_map.get("href") or "").strip()
            if href:
                self._current_href = href
                self._buf = []

    def handle_data(self, data: str) -> None:
        if self._current_href is not None:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._current_href is not None:
            text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            self.anchors.append((self._current_href, text))
            self._current_href = None
            self._buf = []


def parse_ro_board_html(source: str, base_url: str, html: str) -> list[DiscoveredJob]:
    """Extract job cards from eJobs.ro or BestJobs.eu HTML search pages."""
    parser = _AnchorExtractor()
    parser.feed(html or "")
    jobs: list[DiscoveredJob] = []
    seen_urls: set[str] = set()

    href_marker = "/user/locuri-de-munca/" if source == "ejobs" else "/loc-de-munca/"
    # Also extract nearby company names if present in <span class="company-name">...</span>
    company_matches = re.findall(
        r'<[^>]+class="[^"]*company[^"]*"[^>]*>(.*?)</[^>]+>',
        html or "",
        flags=re.IGNORECASE | re.DOTALL,
    )
    cleaned_companies = [strip_html(c) for c in company_matches if strip_html(c)]

    comp_idx = 0
    for href, title in parser.anchors:
        if href_marker not in href:
            continue
        full_url = urljoin(base_url, href).split("?")[0]
        if full_url in seen_urls or not title or len(title) < 3:
            continue
        seen_urls.add(full_url)

        company = (
            cleaned_companies[comp_idx]
            if comp_idx < len(cleaned_companies) and cleaned_companies[comp_idx] != title
            else "Unknown Company"
        )
        comp_idx += 1

        id_match = re.search(r"(\d{5,})", full_url)
        job_id = id_match.group(1) if id_match else _stable_id(source, full_url)

        jobs.append(
            DiscoveredJob(
                source=source,
                source_job_id=job_id,
                company=company,
                role_title=title,
                location="Romania",
                job_url=full_url,
                apply_url=full_url,
                job_description=f"{title} — {company}",
                priority=65,
            )
        )
    return jobs


class _RomanianBoardBaseScraper:
    source_name: str = ""
    base_url: str = ""

    def __init__(
        self,
        *,
        browser_context: BrowserContext | None = None,
        timeout_sec: float = 15.0,
    ) -> None:
        self.browser_context = browser_context
        self.timeout_sec = timeout_sec

    def _build_search_url(self, profile: SearchProfile) -> str:
        raise NotImplementedError

    async def _fetch_html(self, url: str) -> str:
        async with httpx.AsyncClient(
            headers=DEFAULT_HTTP_HEADERS, timeout=self.timeout_sec, follow_redirects=True
        ) as client:
            try:
                resp = await client.get(url)
                if resp.status_code == 200 and len(resp.text) > 1500:
                    return resp.text
            except Exception:
                pass
        if self.browser_context is not None:
            page = await self.browser_context.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=20000)
                await asyncio.sleep(1.5)
                return await page.content()
            except Exception as exc:
                logger.debug("%s Playwright fetch failed: %s", self.source_name, exc)
            finally:
                await page.close()
        return ""

    async def iter_jobs(
        self,
        profile: SearchProfile,
        *,
        skip_ids: set[str] | None = None,
    ) -> AsyncIterator[DiscoveredJob]:
        known = skip_ids or set()
        search_url = self._build_search_url(profile)
        html = await self._fetch_html(search_url)
        if not html:
            return
        jobs = parse_ro_board_html(self.source_name, self.base_url, html)
        for job in jobs[:20]:
            if job.source_job_id in known or job.linkedin_job_id in known:
                continue
            yield job


class EJobsScraper(_RomanianBoardBaseScraper):
    source_name = "ejobs"
    base_url = "https://www.ejobs.ro"

    def _build_search_url(self, profile: SearchProfile) -> str:
        kw = quote_plus(profile.keywords.strip())
        return f"https://www.ejobs.ro/locuri-de-munca/{kw}/"


class BestJobsScraper(_RomanianBoardBaseScraper):
    source_name = "bestjobs"
    base_url = "https://www.bestjobs.eu"

    def _build_search_url(self, profile: SearchProfile) -> str:
        kw = quote_plus(profile.keywords.strip())
        return f"https://www.bestjobs.eu/ro/locuri-de-munca?keyword={kw}"
