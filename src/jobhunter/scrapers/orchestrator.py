"""Multi-source scraper orchestrator with cross-platform priority deduplication."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence

from jobhunter.config import SearchProfile
from jobhunter.scrapers.base import DiscoveredJob, JobScraper

logger = logging.getLogger(__name__)


def deduplicate_discovered_jobs(
    jobs: Sequence[DiscoveredJob],
    *,
    existing_fingerprints: set[str] | None = None,
) -> list[DiscoveredJob]:
    """Collapse cross-platform duplicates keeping the highest-priority source (e.g. Direct ATS > LinkedIn > Aggregator)."""
    known_fps = existing_fingerprints or set()
    best_by_fp: dict[str, DiscoveredJob] = {}
    for job in jobs:
        fp = job.dedup_fingerprint
        if fp in known_fps:
            continue
        prev = best_by_fp.get(fp)
        if prev is None or job.priority > prev.priority:
            best_by_fp[fp] = job
    return sorted(best_by_fp.values(), key=lambda j: j.priority, reverse=True)


class MultiSourceOrchestrator:
    """Runs fast HTTP/API scrapers concurrently (sorted by priority), then yields browser scrapers."""

    def __init__(
        self,
        *,
        http_scrapers: list[JobScraper] | None = None,
        browser_scrapers: list[JobScraper] | None = None,
        max_http_concurrency: int = 4,
    ) -> None:
        self.http_scrapers = http_scrapers or []
        self.browser_scrapers = browser_scrapers or []
        self.max_http_concurrency = max_http_concurrency

    async def iter_profile_jobs(
        self,
        profile: SearchProfile,
        *,
        enabled_sources: set[str] | None = None,
        skip_ids: set[str] | None = None,
        existing_fingerprints: set[str] | None = None,
    ) -> AsyncIterator[DiscoveredJob]:
        seen_fps: set[str] = set(existing_fingerprints or set())
        known_ids = skip_ids or set()

        def _is_enabled(scraper: JobScraper) -> bool:
            if enabled_sources is None:
                return True
            return scraper.source_name.lower() in enabled_sources

        active_http = [s for s in self.http_scrapers if _is_enabled(s)]
        active_browser = [s for s in self.browser_scrapers if _is_enabled(s)]

        # 1. Run fast HTTP/API scrapers concurrently, deduplicate, and yield highest-priority first
        if active_http:
            sem = asyncio.Semaphore(self.max_http_concurrency)

            async def _collect(scraper: JobScraper) -> list[DiscoveredJob]:
                async with sem:
                    out: list[DiscoveredJob] = []
                    try:
                        async for job in scraper.iter_jobs(profile, skip_ids=known_ids):
                            out.append(job)
                    except Exception as exc:
                        logger.warning(
                            "Scraper '%s' failed for profile '%s': %s",
                            scraper.source_name,
                            profile.name,
                            exc,
                        )
                    logger.info(
                        "Scraper '%s' discovered %d candidate(s) for '%s'",
                        scraper.source_name,
                        len(out),
                        profile.name,
                    )
                    return out

            batches = await asyncio.gather(*(_collect(s) for s in active_http))
            all_http_jobs = [job for batch in batches for job in batch]
            deduped = deduplicate_discovered_jobs(all_http_jobs, existing_fingerprints=seen_fps)
            for job in deduped:
                seen_fps.add(job.dedup_fingerprint)
                yield job

        # 2. Stream browser-based scrapers (e.g. LinkedIn, Wellfound, Playwright fallback boards)
        for scraper in active_browser:
            try:
                async for job in scraper.iter_jobs(profile, skip_ids=known_ids):
                    if job.dedup_fingerprint in seen_fps:
                        logger.debug(
                            "Skipping cross-site duplicate from %s: %s — %s",
                            job.source,
                            job.company,
                            job.role_title,
                        )
                        continue
                    seen_fps.add(job.dedup_fingerprint)
                    yield job
            except Exception as exc:
                logger.warning(
                    "Browser scraper '%s' failed for profile '%s': %s",
                    scraper.source_name,
                    profile.name,
                    exc,
                )
