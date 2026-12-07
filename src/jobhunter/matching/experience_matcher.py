"""Two-stage asymmetric Years-of-Experience (YoE) extraction and matching engine."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Sentences talking about company age/history rather than candidate requirements
COMPANY_HISTORY_RE = re.compile(
    r"(?:"
    r"for\s+(?:over\s+|more\s+than\s+)?\d+\+?\s*(?:years?|yrs?)\s*(?:,\s*)?(?:we|our|the\s+company|[A-Z][a-z]+)"
    r"|founded\s+\d+\s*(?:years?|yrs?)\s+ago"
    r"|in\s+business\s+for\s+(?:over\s+)?\d+\s*(?:years?|yrs?)"
    r"|\d+\+?\s*(?:years?|yrs?)\s+of\s+(?:company|business|industry\s+leadership|history|heritage|excellence|innovation|market)"
    r"|cu\s+o\s+(?:istorie|experien[tț][aă]\s+pe\s+pia[tț][aă])\s+de\s+(?:peste\s+)?\d+\s*ani"
    r"|de\s+(?:peste\s+)?\d+\s*ani\s+(?:pe\s+pia[tț][aă]|construim|oferim|suntem)"
    r")",
    re.IGNORECASE,
)

# English & Romanian explicit YoE range patterns: "3-5 years of experience", "2 la 4 ani de experienta"
YOE_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:-|–|—|to|la)\s*(\d{1,2})\+?\s*"
    r"(?:years?|yrs?|ani)\b"
    r"(?:\s+(?:of|de))?\s*"
    r"(?:relevant|professional|commercial|hands-on|practical|proven|industry|software|development|engineering|work|working|production|back-?end|full-?stack|front-?end|java|python|relevant[aă]|profesional[aă])*"
    r"\s*(?:of\s+|de\s+)?"
    r"(?:experience|experien[tț][aă]|in\b|[îi]n\b|working\b|developing\b|building\b)",
    re.IGNORECASE,
)

# Minimum patterns: "at least 5 years", "minimum 4 ani", "minim 3 ani de experienta", "over 6 years of experience"
YOE_MIN_PREFIX_RE = re.compile(
    r"(?:at\s+least|minimum(?:\s+of)?|min\.?|minim(?:um)?|peste|over|more\s+than|\+)"
    r"\s*(\d{1,2})\+?\s*(?:years?|yrs?|ani)\b"
    r"(?:[^.;\n]{0,45}?(?:experience|experien[tț][aă]|in\s+(?:software|backend|java|python|development|engineering)|[îi]n\s+(?:dezvoltare|programare|domeniu)))",
    re.IGNORECASE,
)

# Plus suffix patterns: "5+ years of experience", "4+ ani de experienta", "3+ yrs in Java"
YOE_PLUS_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*\+\s*(?:years?|yrs?|ani)\b"
    r"(?:[^.;\n]{0,45}?(?:experience|experien[tț][aă]|in\b|[îi]n\b|working\b|software|engineering|development|java|python|backend|fullstack))?",
    re.IGNORECASE,
)

# Plain explicit patterns: "5 years of experience", "3 ani experienta"
YOE_PLAIN_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:years?|yrs?|ani)\s+"
    r"(?:(?:of|de)\s+)?"
    r"(?:relevant\s+|professional\s+|commercial\s+|proven\s+|hands-on\s+|practical\s+)?"
    r"(?:experience|experien[tț][aă])\b",
    re.IGNORECASE,
)

# Seniority level brackets (min_yoe, max_yoe)
SENIORITY_BRACKETS: dict[str, tuple[float, float]] = {
    "intern": (0.0, 1.0),
    "junior": (0.0, 2.5),
    "mid": (2.0, 5.5),
    "senior": (5.0, 9.0),
    "staff_plus": (8.0, 20.0),
}

TITLE_SENIORITY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(intern|internship|stagiar|practica|trainee|apprentice)\b", re.I), "intern"),
    (re.compile(r"\b(staff|principal|distinguished|architect|vp|director|head\s+of|cto)\b", re.I), "staff_plus"),
    (re.compile(r"\b(senior|sr\.?|lead|tech\s+lead|team\s+lead)\b", re.I), "senior"),
    (re.compile(r"\b(mid[\s-]?level|middle|intermediate|medior|mid)\b", re.I), "mid"),
    (re.compile(r"\b(junior|jr\.?|entry[\s-]?level|graduate|new\s+grad)\b", re.I), "junior"),
]


@dataclass
class YoEEvaluation:
    allowed: bool
    req_min_years: float | None
    req_max_years: float | None
    inferred_seniority: str = "unspecified"
    reason: str = ""


def _strip_company_history_sentences(text: str) -> str:
    """Remove sentences that clearly describe company history/age rather than job requirements."""
    if not text:
        return ""
    sentences = re.split(r"(?<=[.!?;\n])\s+", text)
    kept = [s for s in sentences if not COMPANY_HISTORY_RE.search(s)]
    return "\n".join(kept)


def extract_explicit_yoe_range(text: str) -> tuple[float | None, float | None]:
    """Extract (min_years, max_years) explicitly required in a job description.

    Returns (None, None) when no reliable candidate experience requirement is found.
    Ignores company age boilerplate and outlier numbers (>15 years).
    """
    cleaned = _strip_company_history_sentences(text)
    if not cleaned:
        return None, None

    mins: list[float] = []
    maxs: list[float] = []

    for m in YOE_RANGE_RE.finditer(cleaned):
        lo, hi = float(m.group(1)), float(m.group(2))
        if 0 <= lo <= hi <= 15:
            mins.append(lo)
            maxs.append(hi)

    # Mask already-matched range spans so their upper bound (e.g. "5 years" in "3-5 years")
    # is not re-matched as a standalone minimum requirement.
    remainder = YOE_RANGE_RE.sub(" ", cleaned)

    for m in YOE_MIN_PREFIX_RE.finditer(remainder):
        val = float(m.group(1))
        if 0 < val <= 15:
            mins.append(val)

    for m in YOE_PLUS_RE.finditer(remainder):
        val = float(m.group(1))
        if 0 < val <= 15:
            mins.append(val)

    for m in YOE_PLAIN_RE.finditer(remainder):
        val = float(m.group(1))
        if 0 < val <= 15:
            mins.append(val)

    if not mins:
        return None, None

    # Use the highest mandatory minimum only if consistent, or median/max bounded cleanly:
    # Usually a JD says "5+ years software engineering, 2+ years Docker" -> primary role req is 5.
    req_min = max(mins)
    req_max = max(maxs) if maxs and max(maxs) >= req_min else None
    return req_min, req_max


def infer_seniority_from_title(role_title: str) -> str:
    """Infer seniority bracket from a job title or board seniority tag."""
    if not role_title:
        return "unspecified"
    for pattern, label in TITLE_SENIORITY_PATTERNS:
        if pattern.search(role_title):
            return label
    return "unspecified"


def check_title_seniority_conflict(
    role_title: str,
    *,
    dev_yoe: float,
    max_over: float,
    max_under: float,
    stated_seniority: str = "",
) -> YoEEvaluation | None:
    """Fast check for obvious seniority conflicts from title or structured board seniority tag."""
    seniority = infer_seniority_from_title(stated_seniority) if stated_seniority else "unspecified"
    if seniority == "unspecified":
        seniority = infer_seniority_from_title(role_title)
    if seniority == "unspecified":
        return None

    s_min, s_max = SENIORITY_BRACKETS[seniority]
    max_allowed = dev_yoe + max_over
    min_allowed = max(0.0, dev_yoe - max_under)

    if s_min > max_allowed:
        return YoEEvaluation(
            allowed=False,
            req_min_years=s_min,
            req_max_years=s_max,
            inferred_seniority=seniority,
            reason=(
                f"Title/seniority '{seniority}' (~{s_min:g}+ yrs) exceeds "
                f"max allowed {max_allowed:g} yrs (dev={dev_yoe:g} + {max_over:g})"
            ),
        )
    if s_max < min_allowed:
        return YoEEvaluation(
            allowed=False,
            req_min_years=s_min,
            req_max_years=s_max,
            inferred_seniority=seniority,
            reason=(
                f"Title/seniority '{seniority}' (<={s_max:g} yrs) is below "
                f"min allowed {min_allowed:g} yrs (dev={dev_yoe:g} - {max_under:g})"
            ),
        )
    return None


def evaluate_yoe_window(
    *,
    dev_yoe: float,
    tolerance: float = 2.0,
    max_over: float | None = None,
    max_under: float | None = None,
    req_min: float | None = None,
    req_max: float | None = None,
    inferred_seniority: str = "unspecified",
    allow_unspecified: bool = True,
) -> YoEEvaluation:
    """Evaluate whether a job's required years of experience fits the developer's asymmetric window.

    Examples:
    - dev_yoe=2, tolerance=2 -> allows [0, 4] yrs (rejects 5+ yrs and Senior/Staff+ when unstated)
    - dev_yoe=6, tolerance=2 -> allows [4, 8] yrs (rejects 0-2 Junior/Intern and 9+ Principal)
    """
    eff_over = tolerance if max_over is None else max_over
    eff_under = tolerance if max_under is None else max_under
    max_allowed = dev_yoe + eff_over
    min_allowed = max(0.0, dev_yoe - eff_under)

    if req_min is not None and req_min > max_allowed:
        return YoEEvaluation(
            allowed=False,
            req_min_years=req_min,
            req_max_years=req_max,
            inferred_seniority=inferred_seniority,
            reason=(
                f"Requires {req_min:g}+ yrs (exceeds {dev_yoe:g} + {eff_over:g} = {max_allowed:g} yrs)"
            ),
        )

    if req_max is not None and req_max < min_allowed:
        return YoEEvaluation(
            allowed=False,
            req_min_years=req_min,
            req_max_years=req_max,
            inferred_seniority=inferred_seniority,
            reason=(
                f"Targets <= {req_max:g} yrs (below {dev_yoe:g} - {eff_under:g} = {min_allowed:g} yrs)"
            ),
        )

    # When explicit numeric years are absent, fall back to inferred seniority bracket
    if req_min is None and req_max is None:
        norm_sen = (inferred_seniority or "unspecified").strip().lower()
        if norm_sen in SENIORITY_BRACKETS:
            s_min, s_max = SENIORITY_BRACKETS[norm_sen]
            if s_min > max_allowed:
                return YoEEvaluation(
                    allowed=False,
                    req_min_years=s_min,
                    req_max_years=s_max,
                    inferred_seniority=norm_sen,
                    reason=(
                        f"Inferred '{norm_sen}' level (~{s_min:g}+ yrs) exceeds "
                        f"max {max_allowed:g} yrs"
                    ),
                )
            if s_max < min_allowed:
                return YoEEvaluation(
                    allowed=False,
                    req_min_years=s_min,
                    req_max_years=s_max,
                    inferred_seniority=norm_sen,
                    reason=(
                        f"Inferred '{norm_sen}' level (<={s_max:g} yrs) is below "
                        f"min {min_allowed:g} yrs"
                    ),
                )
        elif not allow_unspecified:
            return YoEEvaluation(
                allowed=False,
                req_min_years=None,
                req_max_years=None,
                inferred_seniority="unspecified",
                reason="No explicit years of experience stated in job description",
            )

    return YoEEvaluation(
        allowed=True,
        req_min_years=req_min,
        req_max_years=req_max,
        inferred_seniority=inferred_seniority,
        reason="Within experience window",
    )


def evaluate_static_experience_filter(
    *,
    role_title: str,
    job_description: str,
    dev_yoe: float,
    tolerance: float = 2.0,
    max_over: float | None = None,
    max_under: float | None = None,
    stated_seniority: str = "",
) -> YoEEvaluation:
    """Stage-1 zero-token pre-filter combining explicit regex YoE extraction + title seniority."""
    eff_over = tolerance if max_over is None else max_over
    eff_under = tolerance if max_under is None else max_under

    req_min, req_max = extract_explicit_yoe_range(job_description)
    inferred_sen = (
        infer_seniority_from_title(stated_seniority)
        if stated_seniority
        else infer_seniority_from_title(role_title)
    )

    if req_min is not None or req_max is not None:
        return evaluate_yoe_window(
            dev_yoe=dev_yoe,
            tolerance=tolerance,
            max_over=eff_over,
            max_under=eff_under,
            req_min=req_min,
            req_max=req_max,
            inferred_seniority=inferred_sen,
            allow_unspecified=True,
        )

    # No explicit numeric years in JD: check title/board seniority conflict in Stage 1
    title_conflict = check_title_seniority_conflict(
        role_title,
        dev_yoe=dev_yoe,
        max_over=eff_over,
        max_under=eff_under,
        stated_seniority=stated_seniority,
    )
    if title_conflict is not None:
        return title_conflict

    return YoEEvaluation(
        allowed=True,
        req_min_years=None,
        req_max_years=None,
        inferred_seniority=inferred_sen,
        reason="Deferred to Stage-2 LLM seniority evaluation",
    )
