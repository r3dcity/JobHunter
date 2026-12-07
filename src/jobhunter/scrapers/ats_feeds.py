"""Direct ATS public board scrapers (Greenhouse, Lever, Ashby, Workable) + search-driven slug discovery."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote_plus, unquote

import httpx

from jobhunter.config import SearchProfile
from jobhunter.db.repository import Repository
from jobhunter.scrapers.base import DiscoveredJob, matches_profile_query, strip_html

logger = logging.getLogger(__name__)

DISCOVERED_SLUGS_STATE_KEY = "discovered_ats_slugs_v1"

DEFAULT_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html;q=0.9,*/*;q=0.8",
}

_ATS_SLUG_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)\.greenhouse\.io/([a-zA-Z0-9_-]+)", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/([a-zA-Z0-9_-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([a-zA-Z0-9_-]+)", re.I)),
    ("workable", re.compile(r"apply\.workable\.com/([a-zA-Z0-9_-]+)", re.I)),
]

_IGNORED_SLUGS = {"embed", "jobs", "api", "v1", "v0", "j", "search", "login", "apply"}


def extract_ats_slugs_from_html(html: str) -> dict[str, set[str]]:
    """Parse search engine HTML to discover Greenhouse, Lever, Ashby, and Workable board slugs."""
    decoded = unquote(html or "")
    found: dict[str, set[str]] = {
        "greenhouse": set(),
        "lever": set(),
        "ashby": set(),
        "workable": set(),
    }
    for ats, pattern in _ATS_SLUG_PATTERNS:
        for match in pattern.finditer(decoded):
            slug = match.group(1).strip().lower()
            if slug and len(slug) >= 2 and slug not in _IGNORED_SLUGS:
                found[ats].add(slug)
    return found


def parse_greenhouse_payload(slug: str, payload: dict[str, Any]) -> list[DiscoveredJob]:
    jobs: list[DiscoveredJob] = []
    for item in payload.get("jobs") or []:
        job_id = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        url = str(item.get("absolute_url") or "").strip()
        if not job_id or not title or not url:
            continue
        loc_obj = item.get("location") or {}
        location = str(loc_obj.get("name") or "") if isinstance(loc_obj, dict) else str(loc_obj)
        desc = strip_html(str(item.get("content") or ""))
        company = str(item.get("company_name") or slug.replace("-", " ").title()).strip()
        jobs.append(
            DiscoveredJob(
                source="greenhouse",
                source_job_id=f"{slug}_{job_id}",
                company=company,
                role_title=title,
                location=location.strip(),
                job_url=url,
                apply_url=url,
                job_description=desc,
                priority=100,
            )
        )
    return jobs


def parse_lever_payload(slug: str, payload: list[dict[str, Any]]) -> list[DiscoveredJob]:
    jobs: list[DiscoveredJob] = []
    for item in payload or []:
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("id") or "").strip()
        title = str(item.get("text") or "").strip()
        hosted_url = str(item.get("hostedUrl") or "").strip()
        apply_url = str(item.get("applyUrl") or hosted_url).strip()
        if not job_id or not title or not hosted_url:
            continue
        cats = item.get("categories") or {}
        location = str(cats.get("location") or "") if isinstance(cats, dict) else ""
        workplace = str(item.get("workplaceType") or "").strip()
        if workplace and workplace.lower() not in location.lower():
            location = f"{location} ({workplace})".strip() if location else workplace
        desc_parts = [strip_html(str(item.get("descriptionPlain") or item.get("description") or ""))]
        for lst in item.get("lists") or []:
            if isinstance(lst, dict):
                desc_parts.append(str(lst.get("text") or ""))
                desc_parts.append(strip_html(str(lst.get("content") or "")))
        desc = "\n".join(p for p in desc_parts if p).strip()
        company = slug.replace("-", " ").title()
        jobs.append(
            DiscoveredJob(
                source="lever",
                source_job_id=f"{slug}_{job_id}",
                company=company,
                role_title=title,
                location=location.strip(),
                job_url=hosted_url,
                apply_url=apply_url,
                job_description=desc,
                priority=100,
            )
        )
    return jobs


def parse_ashby_payload(slug: str, payload: dict[str, Any]) -> list[DiscoveredJob]:
    jobs: list[DiscoveredJob] = []
    for item in payload.get("jobs") or []:
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        url = str(item.get("jobUrl") or item.get("applyUrl") or "").strip()
        apply_url = str(item.get("applyUrl") or url).strip()
        if not job_id or not title or not url:
            continue
        location = str(item.get("location") or "").strip()
        if item.get("isRemote") and "remote" not in location.lower():
            location = f"{location} (Remote)".strip() if location else "Remote"
        desc = strip_html(str(item.get("descriptionPlain") or item.get("descriptionHtml") or ""))
        company = slug.replace("-", " ").title()
        jobs.append(
            DiscoveredJob(
                source="ashby",
                source_job_id=f"{slug}_{job_id}",
                company=company,
                role_title=title,
                location=location,
                job_url=url,
                apply_url=apply_url,
                job_description=desc,
                priority=100,
            )
        )
    return jobs


def parse_workable_payload(slug: str, payload: dict[str, Any]) -> list[DiscoveredJob]:
    jobs: list[DiscoveredJob] = []
    for item in payload.get("results") or payload.get("jobs") or []:
        if not isinstance(item, dict):
            continue
        shortcode = str(item.get("shortcode") or item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        if not shortcode or not title:
            continue
        url = str(item.get("url") or f"https://apply.workable.com/{slug}/j/{shortcode}/").strip()
        loc_parts = []
        loc = item.get("location")
        if isinstance(loc, dict):
            loc_parts.extend(str(loc.get(k) or "") for k in ("city", "region", "country"))
        elif isinstance(loc, str):
            loc_parts.append(loc)
        if item.get("remote") or item.get("telecommuting"):
            loc_parts.append("Remote")
        location = ", ".join(p.strip() for p in loc_parts if p and p.strip())
        desc = strip_html(str(item.get("description") or item.get("requirements") or ""))
        company = slug.replace("-", " ").title()
        jobs.append(
            DiscoveredJob(
                source="workable",
                source_job_id=f"{slug}_{shortcode}",
                company=company,
                role_title=title,
                location=location,
                job_url=url,
                apply_url=url,
                job_description=desc,
                priority=95,
            )
        )
    return jobs


class DirectATSScraper:
    """Scrapes public Greenhouse, Lever, Ashby, and Workable JSON endpoints + discovers new slugs."""

    source_name = "ats_direct"

    def __init__(
        self,
        *,
        configured_slugs: dict[str, list[str]] | None = None,
        repo: Repository | None = None,
        enable_search_discovery: bool = True,
        timeout_sec: float = 15.0,
    ) -> None:
        self.configured_slugs = configured_slugs or {}
        self.repo = repo
        self.enable_search_discovery = enable_search_discovery
        self.timeout_sec = timeout_sec

    def _load_cached_slugs(self) -> dict[str, set[str]]:
        merged: dict[str, set[str]] = {
            "greenhouse": set(),
            "lever": set(),
            "ashby": set(),
            "workable": set(),
        }
        for ats, slugs in self.configured_slugs.items():
            key = ats.strip().lower()
            if key in merged:
                merged[key].update(s.strip().lower() for s in slugs if s.strip())
        if self.repo is not None:
            raw = self.repo.get_state(DISCOVERED_SLUGS_STATE_KEY)
            if raw:
                try:
                    cached = json.loads(raw)
                    for ats, slugs in cached.items():
                        if ats in merged and isinstance(slugs, list):
                            merged[ats].update(str(s).strip().lower() for s in slugs if s)
                except Exception:
                    pass
        return merged

    def _save_cached_slugs(self, slugs_by_ats: dict[str, set[str]]) -> None:
        if self.repo is None:
            return
        serialized = {k: sorted(v)[:80] for k, v in slugs_by_ats.items()}
        try:
            self.repo.set_state(DISCOVERED_SLUGS_STATE_KEY, json.dumps(serialized))
        except Exception:
            pass

    async def _discover_slugs_via_search(
        self, client: httpx.AsyncClient, profile: SearchProfile
    ) -> dict[str, set[str]]:
        queries = [
            f'site:boards.greenhouse.io "{profile.keywords}" {profile.location}'.strip(),
            f'site:jobs.lever.co "{profile.keywords}" {profile.location}'.strip(),
            f'site:jobs.ashbyhq.com "{profile.keywords}" {profile.location}'.strip(),
            f'site:apply.workable.com "{profile.keywords}" {profile.location}'.strip(),
        ]
        discovered: dict[str, set[str]] = {
            "greenhouse": set(),
            "lever": set(),
            "ashby": set(),
            "workable": set(),
        }
        for q in queries:
            try:
                url = f"https://html.duckduckgo.com/html/?q={quote_plus(q)}"
                resp = await client.get(url, follow_redirects=True)
                if resp.status_code == 200 and resp.text:
                    found = extract_ats_slugs_from_html(resp.text)
                    for ats, slugs in found.items():
                        discovered[ats].update(slugs)
                await asyncio.sleep(0.4)
            except Exception as exc:
                logger.debug("ATS search discovery query failed (%s): %s", q, exc)
        return discovered

    async def _fetch_board_jobs(
        self, client: httpx.AsyncClient, ats: str, slug: str
    ) -> list[DiscoveredJob]:
        try:
            if ats == "greenhouse":
                resp = await client.get(
                    f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
                )
                if resp.status_code == 200:
                    return parse_greenhouse_payload(slug, resp.json())
            elif ats == "lever":
                resp = await client.get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
                if resp.status_code == 200 and isinstance(resp.json(), list):
                    return parse_lever_payload(slug, resp.json())
            elif ats == "ashby":
                resp = await client.get(
                    f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
                )
                if resp.status_code == 200:
                    return parse_ashby_payload(slug, resp.json())
            elif ats == "workable":
                resp = await client.post(
                    f"https://apply.workable.com/api/v3/accounts/{slug}/jobs",
                    json={"query": "", "location": [], "department": [], "worktype": []},
                )
                if resp.status_code == 200:
                    return parse_workable_payload(slug, resp.json())
        except Exception as exc:
            logger.debug("Direct ATS fetch failed for %s/%s: %s", ats, slug, exc)
        return []

    async def iter_jobs(
        self,
        profile: SearchProfile,
        *,
        skip_ids: set[str] | None = None,
    ) -> AsyncIterator[DiscoveredJob]:
        known = skip_ids or set()
        slugs_by_ats = self._load_cached_slugs()

        async with httpx.AsyncClient(
            headers=DEFAULT_HTTP_HEADERS, timeout=self.timeout_sec
        ) as client:
            if self.enable_search_discovery:
                newly_found = await self._discover_slugs_via_search(client, profile)
                added = 0
                for ats, found_set in newly_found.items():
                    before = len(slugs_by_ats[ats])
                    slugs_by_ats[ats].update(found_set)
                    added += len(slugs_by_ats[ats]) - before
                if added > 0:
                    self._save_cached_slugs(slugs_by_ats)
                    logger.info("ATS search discovery found %d new company board slug(s).", added)

            tasks = [
                (ats, slug)
                for ats, slugs in slugs_by_ats.items()
                for slug in sorted(slugs)[:25]
            ]
            if not tasks:
                return

            sem = asyncio.Semaphore(6)

            async def _bounded_fetch(ats: str, slug: str) -> list[DiscoveredJob]:
                async with sem:
                    return await self._fetch_board_jobs(client, ats, slug)

            batches = await asyncio.gather(*(_bounded_fetch(a, s) for a, s in tasks))
            for batch in batches:
                for job in batch:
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
