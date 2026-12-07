"""Tests for ATS platform detection, LinkedIn URL builder, static filters, and rate limiter."""

from __future__ import annotations

from jobhunter.apply.ats_adapters import detect_ats_platform
from jobhunter.apply.linkedin_scraper import (
    ScrapedJob,
    build_linkedin_search_url,
    passes_static_filters,
)
from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.config import SearchFilters, SearchProfile


def test_detect_ats_platform() -> None:
    assert detect_ats_platform("https://job-boards.greenhouse.io/acme/jobs/123") == "Greenhouse"
    assert detect_ats_platform("https://jobs.lever.co/stripe/abc") == "Lever"
    assert detect_ats_platform("https://jobs.ashbyhq.com/linear/xyz") == "Ashby"
    assert detect_ats_platform("https://apply.workable.com/company/j/123/") == "Workable"
    assert detect_ats_platform("https://acme.wd5.myworkdayjobs.com/careers") == "Workday"
    assert detect_ats_platform("https://careers.randomcompany.io/apply") == "Custom ATS"


def test_build_linkedin_search_url() -> None:
    profile = SearchProfile(
        name="Remote Python",
        keywords="Python Engineer",
        location="United States",
        remote_only=True,
        easy_apply_only=False,
        posted_within_seconds=86400,
    )
    url = build_linkedin_search_url(profile, start=25)
    assert "keywords=Python+Engineer" in url
    assert "f_WT=2" in url
    assert "f_TPR=r86400" in url
    assert "f_AL=true" not in url
    assert "start=25" in url


def test_passes_static_filters() -> None:
    filters = SearchFilters(
        company_blacklist=["Current Employer"],
        title_exclude_keywords=["Intern", "Director"],
        description_exclude_keywords=["TS/SCI"],
    )
    good_job = ScrapedJob(
        linkedin_job_id="1",
        company="Stripe",
        role_title="Senior Backend Engineer",
        location="Remote",
        job_url="https://linkedin.com/jobs/view/1",
        job_description="Build distributed APIs in Python.",
        is_easy_apply=True,
    )
    assert passes_static_filters(good_job, filters)[0] is True

    blocked_job = ScrapedJob(
        linkedin_job_id="2",
        company="Current Employer LLC",
        role_title="Backend Engineer",
        location="Remote",
        job_url="https://linkedin.com/jobs/view/2",
        job_description="Python",
        is_easy_apply=True,
    )
    assert passes_static_filters(blocked_job, filters)[0] is False


def test_rate_limiter_cap_and_circuit_breaker() -> None:
    rl = RateLimiter(daily_cap=10)
    assert rl.can_apply(9) is True
    assert rl.can_apply(10) is False
    rl.trip("LinkedIn checkpoint")
    assert rl.can_apply(0) is False
