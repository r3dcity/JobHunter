"""Unified DiscoveredJob schema, scraper protocol, and shared query/filter helpers."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from html import unescape
from typing import Protocol

from jobhunter.config import SearchFilters, SearchProfile
from jobhunter.db.repository import compute_dedup_fingerprint

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[a-z0-9+#.]{2,}", re.I)

# Common filler words ignored when checking if a job title/JD matches profile keywords
_STOP_WORDS = {
    "and",
    "or",
    "the",
    "for",
    "with",
    "developer",
    "engineer",
    "engineeer",
    "software",
    "remote",
    "senior",
    "junior",
    "mid",
    "level",
}

SOURCE_PRIORITY: dict[str, int] = {
    "greenhouse": 100,
    "lever": 100,
    "ashby": 100,
    "workable": 95,
    "linkedin": 85,
    "devjob": 75,
    "nofluffjobs": 75,
    "justjoinit": 75,
    "remoteok": 70,
    "weworkremotely": 70,
    "ejobs": 65,
    "bestjobs": 65,
    "wellfound": 65,
    "indeed": 55,
    "glassdoor": 50,
}


@dataclass
class DiscoveredJob:
    source: str
    source_job_id: str
    company: str
    role_title: str
    location: str
    job_url: str
    apply_url: str = ""
    job_description: str = ""
    is_easy_apply: bool = False
    stated_seniority: str = ""
    priority: int = 0
    dedup_fingerprint: str = field(default="", init=False)

    def __post_init__(self) -> None:
        self.source = (self.source or "linkedin").strip().lower()
        if not self.priority:
            self.priority = SOURCE_PRIORITY.get(self.source, 50)
        self.dedup_fingerprint = compute_dedup_fingerprint(
            self.company, self.role_title, self.location
        )

    @property
    def linkedin_job_id(self) -> str:
        """Backward-compatible accessor for LinkedIn IDs or synthetic source IDs."""
        if self.source == "linkedin":
            return self.source_job_id
        return f"{self.source}-{self.source_job_id}"

    @property
    def effective_apply_url(self) -> str:
        return self.apply_url or self.job_url


class JobScraper(Protocol):
    source_name: str

    def iter_jobs(
        self,
        profile: SearchProfile,
        *,
        skip_ids: set[str] | None = None,
    ) -> AsyncIterator[DiscoveredJob]: ...


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = _HTML_TAG_RE.sub(" ", unescape(raw))
    return _WS_RE.sub(" ", text).strip()


def matches_profile_query(
    *,
    role_title: str,
    job_description: str,
    location: str,
    profile: SearchProfile,
) -> bool:
    """Check whether a job from an API feed loosely matches a SearchProfile's keywords & remote/location prefs."""
    kw_tokens = [t.lower() for t in _WORD_RE.findall(profile.keywords)]
    core_tokens = [t for t in kw_tokens if t not in _STOP_WORDS]
    check_tokens = core_tokens or kw_tokens

    haystack_title = (role_title or "").lower()
    haystack_full = f"{haystack_title} {(job_description or '')[:3000].lower()}"

    if check_tokens:
        # Require at least one core keyword in title OR >= 50% of core keywords in title+JD
        in_title = any(tok in haystack_title for tok in check_tokens)
        hits = sum(1 for tok in check_tokens if tok in haystack_full)
        if not in_title and hits < max(1, (len(check_tokens) + 1) // 2):
            return False

    loc_l = (location or "").lower()
    if profile.remote_only:
        is_remote = any(
            m in f"{loc_l} {haystack_title}"
            for m in ("remote", "anywhere", "worldwide", "distributed", "la distan", "work from home")
        )
        if not is_remote:
            return False

    if profile.location:
        prof_loc = profile.location.strip().lower()
        if prof_loc == "european union":
            eu_ok = any(
                m in loc_l
                for m in (
                    "europe",
                    "eu",
                    "emea",
                    "remote",
                    "worldwide",
                    "anywhere",
                    "romania",
                    "germany",
                    "netherlands",
                    "poland",
                    "france",
                    "spain",
                    "ireland",
                    "uk",
                    "austria",
                    "czech",
                    "bulgaria",
                    "hungary",
                )
            )
            if loc_l and not eu_ok:
                return False
        elif prof_loc not in loc_l and not any(
            m in loc_l for m in ("remote", "worldwide", "anywhere", "europe", "emea")
        ):
            if loc_l:
                return False

    return True


def passes_static_filters_discovered(
    job: DiscoveredJob, filters: SearchFilters
) -> tuple[bool, str]:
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
