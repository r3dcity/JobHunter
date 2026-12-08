"""Stage 1 (<5 ms): Hard eligibility gates (spoken languages, YoE) & normalized skill/TF-IDF matching."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from jobhunter.config import CandidateKB

# Canonical spoken languages & multilingual requirement cues
SPOKEN_LANGUAGE_ALIASES: dict[str, list[str]] = {
    "german": [
        r"\bgerman\s*(speaker|speaking|fluent|native|required|mandatory|c1|c2|b2)\b",
        r"\b(fluent|native|proficient|business)\s+(in\s+)?german\b",
        r"\bdeutsch(kenntnisse|sprachig|e\s+sprache)?\b",
        r"\bvorbitor\s+de\s+german[aă]\b",
        r"\blimba\s+german[aă]\b",
    ],
    "french": [
        r"\bfrench\s*(speaker|speaking|fluent|native|required|mandatory|c1|c2|b2)\b",
        r"\b(fluent|native|proficient|business)\s+(in\s+)?french\b",
        r"\bfran[cç]ais\s+(courant|natif|exig[eé])\b",
        r"\blimba\s+francez[aă]\b",
    ],
    "spanish": [
        r"\bspanish\s*(speaker|speaking|fluent|native|required|mandatory|c1|c2|b2)\b",
        r"\b(fluent|native|proficient)\s+(in\s+)?spanish\b",
        r"\bespa[nñ]ol\s+(fluido|nativo)\b",
    ],
    "italian": [
        r"\bitalian\s*(speaker|speaking|fluent|native|required|mandatory|c1|c2|b2)\b",
        r"\b(fluent|native|proficient)\s+(in\s+)?italian\b",
    ],
    "dutch": [
        r"\bdutch\s*(speaker|speaking|fluent|native|required|mandatory|c1|c2|b2)\b",
        r"\b(fluent|native|proficient)\s+(in\s+)?dutch\b",
        r"\bnederlands\s+(vloeiend|vereist)\b",
    ],
    "polish": [
        r"\bpolish\s*(speaker|speaking|fluent|native|required|mandatory|c1|c2|b2)\b",
        r"\b(fluent|native)\s+(in\s+)?polish\b",
    ],
    "japanese": [
        r"\bjapanese\s*(speaker|speaking|fluent|native|required|n1|n2)\b",
        r"\b(fluent|native)\s+(in\s+)?japanese\b",
    ],
}

# Canonical tech skill taxonomy with common aliases for lexical recall
SKILL_TAXONOMY: dict[str, list[str]] = {
    "java": [r"\bjava\b", r"\bjdk\b", r"\bjvm\b"],
    "spring": [r"\bspring\s*boot\b", r"\bspring\b", r"\bspring\s*cloud\b"],
    "kotlin": [r"\bkotlin\b"],
    "python": [r"\bpython\b"],
    "fastapi": [r"\bfastapi\b"],
    "django": [r"\bdjango\b"],
    "javascript": [r"\bjavascript\b", r"\bnode\.?js\b"],
    "typescript": [r"\btypescript\b"],
    "react": [r"\breact(\.?js)?\b"],
    "angular": [r"\bangular\b"],
    "go": [r"\bgolang\b"],
    "rust": [r"\brust\b"],
    "csharp": [r"\bc#\b", r"\b\.net\b", r"\bdotnet\b", r"\basp\.net\b"],
    "cpp": [r"\bc\+\+\b"],
    "sql": [r"\bsql\b", r"\bmysql\b", r"\bpostgres(ql)?\b", r"\boracle\b", r"\bmssql\b"],
    "nosql": [r"\bmongodb\b", r"\bredis\b", r"\bcassandra\b", r"\bdynamodb\b", r"\belasticsearch\b"],
    "kafka": [r"\bkafka\b", r"\brabbitmq\b", r"\bactivemq\b"],
    "docker": [r"\bdocker\b", r"\bcontainers?\b"],
    "kubernetes": [r"\bkubernetes\b", r"\bk8s\b", r"\bhelm\b"],
    "aws": [r"\baws\b", r"\bamazon\s+web\s+services\b"],
    "gcp": [r"\bgcp\b", r"\bgoogle\s+cloud\b"],
    "azure": [r"\bazure\b"],
    "microservices": [r"\bmicroservices?\b", r"\bdistributed\s+systems?\b"],
    "rest_api": [r"\brest(ful)?\s*(api|apis|services?)?\b", r"\bgraphql\b", r"\bgrpc\b"],
    "ci_cd": [r"\bci/?cd\b", r"\bjenkins\b", r"\bgithub\s+actions\b", r"\bgitlab\s+ci\b"],
    "git": [r"\bgit\b"],
    "hibernate": [r"\bhibernate\b", r"\bjpa\b"],
    "maven_gradle": [r"\bmaven\b", r"\bgradle\b"],
    "playwright": [r"\bplaywright\b", r"\bselenium\b"],
    "llm_ai": [r"\bllm\b", r"\blangchain\b", r"\brag\b", r"\bgenerative\s+ai\b", r"\bopenai\b", r"\bgemini\b"],
    "ml_research": [r"\bpytorch\b", r"\btensorflow\b", r"\bcomputer\s+vision\b", r"\bdeep\s+learning\b"],
    "ios_mobile": [r"\bswift\b", r"\bobjective-c\b", r"\bxcode\b", r"\bflutter\b", r"\breact\s+native\b"],
}

YOE_PATTERN = re.compile(
    r"(?:minimum|at\s+least|min\.?|cu\s+minim)?\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?|ani)\s+"
    r"(?:of\s+)?(?:experience|exp\.?|experien[tț][aă]|professional|relevant|in\s+software)",
    re.I,
)

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "you", "your", "are", "our", "will",
    "have", "has", "not", "but", "can", "all", "more", "about", "work", "team", "role", "job",
    "experience", "years", "strong", "skills", "looking", "join", "company", "remote", "hybrid",
    "sau", "pentru", "care", "este", "sunt", "din", "prin", "mai", "fost", "dacă", "daca",
}

TOKEN_RE = re.compile(r"[a-zA-Z0-9+#]{2,}")


@dataclass
class Stage1Result:
    eligible: bool
    disqualifier_reason: str = ""
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    skill_recall: float = 0.0
    lexical_cosine: float = 0.0
    required_yoe: int | None = None

    def to_feature_dict(self) -> dict[str, object]:
        return {
            "eligible": self.eligible,
            "disqualifier_reason": self.disqualifier_reason,
            "matched_skills": self.matched_skills,
            "missing_skills": self.missing_skills,
            "skill_recall": round(self.skill_recall, 4),
            "lexical_cosine": round(self.lexical_cosine, 4),
            "required_yoe": self.required_yoe,
        }


def extract_skills(text: str) -> set[str]:
    found: set[str] = set()
    for canonical, patterns in SKILL_TAXONOMY.items():
        if any(re.search(pat, text, re.I) for pat in patterns):
            found.add(canonical)
    return found


def compute_lexical_cosine(text_a: str, text_b: str) -> float:
    """Fast sub-millisecond bag-of-tokens cosine similarity (log-TF weighted)."""
    tokens_a = [t.lower() for t in TOKEN_RE.findall(text_a) if t.lower() not in STOPWORDS]
    tokens_b = [t.lower() for t in TOKEN_RE.findall(text_b) if t.lower() not in STOPWORDS]
    if not tokens_a or not tokens_b:
        return 0.0

    ca = Counter(tokens_a)
    cb = Counter(tokens_b)
    wa = {k: 1.0 + math.log(v) for k, v in ca.items()}
    wb = {k: 1.0 + math.log(v) for k, v in cb.items()}

    dot = sum(wa[k] * wb[k] for k in wa.keys() & wb.keys())
    norm_a = math.sqrt(sum(v * v for v in wa.values()))
    norm_b = math.sqrt(sum(v * v for v in wb.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def _check_spoken_language_gate(
    *,
    role_title: str,
    job_description: str,
    candidate_languages: list[str],
) -> str:
    spoken_set = {lang.strip().lower() for lang in candidate_languages if lang.strip()}
    if not spoken_set:
        return ""

    # Check title aggressively (e.g., "(German Speaker)") and JD for mandatory language phrases
    combined = f"{role_title}\n{job_description[:4500]}"
    for lang_key, patterns in SPOKEN_LANGUAGE_ALIASES.items():
        if lang_key in spoken_set:
            continue
        if any(re.search(pat, combined, re.I) for pat in patterns):
            # Ignore if the JD explicitly labels the language as optional/nice-to-have
            nice_to_have = re.search(
                rf"(nice\s+to\s+have|plus|bonus|optional|advantage)[^\n]{{0,50}}\b{lang_key}\b",
                combined,
                re.I,
            )
            if not nice_to_have:
                return f"Mandatory spoken language mismatch: job requires {lang_key.title()}."
    return ""


def evaluate_stage1_constraints(
    *,
    role_title: str,
    job_description: str,
    cv_text: str,
    candidate_kb: CandidateKB,
    yoe_stretch_tolerance: int = 3,
) -> Stage1Result:
    """Run deterministic hard-constraint checks and lexical skill coverage in <5 ms."""
    lang_veto = _check_spoken_language_gate(
        role_title=role_title,
        job_description=job_description,
        candidate_languages=candidate_kb.spoken_languages,
    )

    cand_yoe = candidate_kb.preferences.total_years_experience
    from jobhunter.matching.experience_matcher import extract_explicit_yoe_range

    req_min, _req_max = extract_explicit_yoe_range(job_description[:4500])
    required_yoe = int(round(req_min)) if req_min is not None else None
    yoe_veto = ""
    if (
        cand_yoe > 0
        and required_yoe is not None
        and required_yoe <= 20
        and required_yoe > cand_yoe + yoe_stretch_tolerance
    ):
        yoe_veto = (
            f"Experience gap: job requires {required_yoe}+ years vs candidate {cand_yoe} years."
        )

    cv_corpus = cv_text + "\n" + " ".join(candidate_kb.approved_skills)
    cv_skills = extract_skills(cv_corpus)
    jd_skills = extract_skills(f"{role_title}\n{job_description}")

    matched = sorted(cv_skills & jd_skills)
    missing = sorted(jd_skills - cv_skills)
    skill_recall = (len(matched) / len(jd_skills)) if jd_skills else 0.5
    lexical_cosine = compute_lexical_cosine(cv_corpus, f"{role_title}\n{job_description}")

    disqualifier = lang_veto or yoe_veto
    return Stage1Result(
        eligible=(disqualifier == ""),
        disqualifier_reason=disqualifier,
        matched_skills=matched,
        missing_skills=missing,
        skill_recall=skill_recall,
        lexical_cosine=lexical_cosine,
        required_yoe=required_yoe,
    )
