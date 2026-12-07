"""Matches inbound job-related emails to tracked Application records."""

from __future__ import annotations

import re
from dataclasses import dataclass

from jobhunter.db.models import Application


@dataclass
class MatchResult:
    application: Application | None
    confidence: float
    ambiguous_candidates: list[Application]


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _extract_sender_domain(sender: str) -> str:
    match = re.search(r"@([A-Za-z0-9.-]+)", sender)
    if not match:
        return ""
    domain = match.group(1).lower()
    # Strip common mail subdomains
    parts = domain.split(".")
    if len(parts) >= 2:
        return parts[-2]
    return domain


def match_email_to_application(
    *,
    applications: list[Application],
    sender: str,
    subject: str,
    body_text: str,
    company_guess: str = "",
    role_guess: str = "",
) -> MatchResult:
    """Score active applications against an inbound email and return the best match."""
    if not applications:
        return MatchResult(application=None, confidence=0.0, ambiguous_candidates=[])

    haystack = _normalize(f"{sender} {subject} {body_text[:1500]}")
    sender_root = _extract_sender_domain(sender)
    norm_company_guess = _normalize(company_guess)
    norm_role_guess = _normalize(role_guess)

    scored: list[tuple[float, Application]] = []
    for app in applications:
        score = 0.0
        comp_norm = _normalize(app.company)
        role_norm = _normalize(app.role_title)

        if not comp_norm:
            continue

        # 1. Exact or substring match against Gemini's company guess
        if norm_company_guess and (
            comp_norm == norm_company_guess
            or comp_norm in norm_company_guess
            or norm_company_guess in comp_norm
        ):
            score += 0.55

        # 2. Company name appears in sender/subject/body
        if comp_norm in haystack:
            score += 0.25

        # 3. Sender domain matches company name token (e.g. @stripe.com -> Stripe)
        comp_compact = comp_norm.replace(" ", "")
        if sender_root and len(sender_root) >= 3 and sender_root in comp_compact:
            score += 0.25

        # 4. Role title match
        if role_norm and (
            (norm_role_guess and (role_norm in norm_role_guess or norm_role_guess in role_norm))
            or role_norm in haystack
        ):
            score += 0.20

        if score > 0:
            scored.append((min(score, 1.0), app))

    if not scored:
        return MatchResult(application=None, confidence=0.0, ambiguous_candidates=[])

    scored.sort(key=lambda pair: pair[0], reverse=True)
    best_score, best_app = scored[0]
    if best_score < 0.45:
        return MatchResult(application=None, confidence=best_score, ambiguous_candidates=[])

    # Detect multiple open roles at the same company with tied confidence
    ambiguous = [
        app for sc, app in scored[1:] if abs(best_score - sc) <= 0.05 and sc >= 0.45
    ]
    return MatchResult(
        application=best_app,
        confidence=best_score,
        ambiguous_candidates=ambiguous,
    )
