"""Multi-website job discovery scrapers and deduplicating orchestrator."""

from jobhunter.scrapers.base import (
    DiscoveredJob,
    JobScraper,
    matches_profile_query,
    passes_static_filters_discovered,
)
from jobhunter.scrapers.orchestrator import MultiSourceOrchestrator

__all__ = [
    "DiscoveredJob",
    "JobScraper",
    "MultiSourceOrchestrator",
    "matches_profile_query",
    "passes_static_filters_discovered",
]
