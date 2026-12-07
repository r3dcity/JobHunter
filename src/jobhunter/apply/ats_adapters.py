"""Tier 1 deterministic ATS adapters for common external platforms (Greenhouse, Lever, Ashby, Workable, SmartRecruiters)."""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import Page

from jobhunter.config import CandidateKB

logger = logging.getLogger(__name__)

ATS_HOST_MAP: dict[str, str] = {
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
    "ashbyhq.com": "Ashby",
    "workable.com": "Workable",
    "smartrecruiters.com": "SmartRecruiters",
    "myworkdayjobs.com": "Workday",
    "icims.com": "iCIMS",
    "taleo.net": "Taleo",
    "teamtailor.com": "Teamtailor",
    "personio.de": "Personio",
    "personio.com": "Personio",
    "bamboohr.com": "BambooHR",
    "recruitee.com": "Recruitee",
    "breezy.hr": "BreezyHR",
    "applytojob.com": "JazzHR",
    "comeet.com": "Comeet",
    "dover.com": "Dover",
    "ejobs.ro": "eJobs",
    "bestjobs.eu": "BestJobs",
    "devjob.ro": "DevJob",
    "nofluffjobs.com": "NoFluffJobs",
    "justjoin.it": "JustJoin.it",
}


def detect_ats_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    for domain_suffix, name in ATS_HOST_MAP.items():
        if host == domain_suffix or host.endswith(f".{domain_suffix}"):
            return name
    return "Custom ATS"


async def _fill_if_present(page: Page, selectors: list[str], value: str) -> bool:
    if not value:
        return False
    for frame in page.frames:
        for sel in selectors:
            loc = frame.locator(sel).first
            try:
                if await loc.count() > 0:
                    await loc.fill(value, timeout=2500)
                    return True
            except Exception:
                continue
    return False


async def _upload_cv_if_present(page: Page, selectors: list[str], pdf_path: Path) -> bool:
    for frame in page.frames:
        for sel in selectors:
            loc = frame.locator(sel).first
            try:
                if await loc.count() > 0:
                    await loc.set_input_files(str(pdf_path), timeout=3000)
                    return True
            except Exception:
                continue
    return False


async def prefill_known_ats_fields(
    *,
    page: Page,
    platform: str,
    kb: CandidateKB,
    cv_pdf_path: Path,
) -> dict[str, str]:
    """Deterministically fill standard profile fields and upload CV with zero LLM calls."""
    p = kb.personal
    filled: dict[str, str] = {}

    if platform == "Greenhouse":
        if await _fill_if_present(page, ["#first_name", "input[name='first_name']"], p.first_name):
            filled["First Name"] = p.first_name
        if await _fill_if_present(page, ["#last_name", "input[name='last_name']"], p.last_name):
            filled["Last Name"] = p.last_name
        if await _fill_if_present(page, ["#email", "input[name='email']"], p.email):
            filled["Email"] = p.email
        if await _fill_if_present(page, ["#phone", "input[name='phone']"], p.phone):
            filled["Phone"] = p.phone
        await _upload_cv_if_present(page, ["input[type='file'][name*='resume']", "input[type='file']"], cv_pdf_path)

    elif platform == "Lever":
        if await _fill_if_present(page, ["input[name='name']"], p.full_name):
            filled["Full Name"] = p.full_name
        if await _fill_if_present(page, ["input[name='email']"], p.email):
            filled["Email"] = p.email
        if await _fill_if_present(page, ["input[name='phone']"], p.phone):
            filled["Phone"] = p.phone
        if await _fill_if_present(page, ["input[name='urls[LinkedIn]']"], p.linkedin_url):
            filled["LinkedIn"] = p.linkedin_url
        if await _fill_if_present(page, ["input[name='urls[GitHub]']"], p.github_url):
            filled["GitHub"] = p.github_url
        await _upload_cv_if_present(page, ["input[name='resume']", "input[type='file']"], cv_pdf_path)

    elif platform in {
        "Ashby",
        "Workable",
        "SmartRecruiters",
        "Teamtailor",
        "Personio",
        "BambooHR",
        "Recruitee",
        "BreezyHR",
        "JazzHR",
        "Comeet",
        "Dover",
    }:
        if await _fill_if_present(page, ["input[name*='first' i]", "input[autocomplete='given-name']"], p.first_name):
            filled["First Name"] = p.first_name
        if await _fill_if_present(page, ["input[name*='last' i]", "input[autocomplete='family-name']"], p.last_name):
            filled["Last Name"] = p.last_name
        if await _fill_if_present(page, ["input[name='name']", "input[autocomplete='name']"], p.full_name):
            filled["Full Name"] = p.full_name
        if await _fill_if_present(page, ["input[type='email']", "input[name*='email' i]"], p.email):
            filled["Email"] = p.email
        if await _fill_if_present(page, ["input[type='tel']", "input[name*='phone' i]"], p.phone):
            filled["Phone"] = p.phone
        await _upload_cv_if_present(page, ["input[type='file']"], cv_pdf_path)

    logger.info("Tier 1 prefilled %d standard fields on %s", len(filled), platform)
    return filled
