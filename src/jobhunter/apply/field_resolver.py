"""Field-level local form resolution engine (Canonical rules + Per-skill YoE + QAMemory + Option matcher).

Resolves individual form fields locally with 0 cloud LLM tokens and returns only the genuinely
unresolved subset (e.g., open-ended company-specific essay questions) for minimal LLM fallback.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from jobhunter.apply.universal_ui.widget_primitives import split_phone_number
from jobhunter.config import CandidateKB

if TYPE_CHECKING:
    from jobhunter.db.repository import Repository

logger = logging.getLogger(__name__)

_PLACEHOLDER_SELECT_RE = re.compile(
    r"^(select|choose|pick|please\s+select|selecta[tț]i|alege[tț]i|--+|none|\s*)$",
    re.I,
)
_YES_SYNONYMS = {"yes", "da", "true", "ja", "oui", "sí", "si", "i do", "i am", "agree", "accept"}
_NO_SYNONYMS = {"no", "nu", "false", "nein", "non", "i do not", "i am not"}
_DECLINE_SYNONYMS = (
    "prefer not",
    "decline",
    "do not wish",
    "don't wish",
    "not to say",
    "not to disclose",
    "choose not",
    "nu doresc",
)
_COMPANY_SPECIFIC_RE = re.compile(
    r"(why\s+(do\s+you\s+want|are\s+you\s+interested|this\s+(company|role))|"
    r"what\s+excites\s+you|cover\s+letter|scrisoare\s+de\s+inten|about\s+our\s+company)",
    re.I,
)
_NON_WORD_RE = re.compile(r"[^a-z0-9+#]+")
_YOE_QUESTION_RE = re.compile(
    r"(how\s+many\s+years|years\s+of\s+(?:work\s+)?experience|c[aâ][tț]i\s+ani\s+de\s+experien)",
    re.I,
)
_CONSENT_RE = re.compile(
    r"(gdpr|privacy|terms|consent|policy|acknowledge|certify|confirm|data\s+processing|"
    r"prelucrarea\s+datelor|termeni|confiden[tț]ialitate|acord)",
    re.I,
)
_MARKETING_RE = re.compile(
    r"(follow\s+company|urm[aă]re[sș]te|newsletter|marketing|job\s+alerts|promotional|future\s+opportunities)",
    re.I,
)


def normalize_question_key(text: str) -> str:
    """Normalize a form label into a canonical lookup key for QAMemory."""
    cleaned = re.sub(r"\*", " ", (text or "").lower())
    cleaned = re.sub(r"\boption:\s*", " ", cleaned)
    cleaned = _NON_WORD_RE.sub(" ", cleaned).strip()
    return cleaned[:240]


def _token_jaccard(a: str, b: str) -> float:
    sa = {t for t in a.split() if len(t) >= 2}
    sb = {t for t in b.split() if len(t) >= 2}
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def extract_skill_yoe_map(kb: CandidateKB, cv_text: str = "") -> dict[str, int]:
    """Build a canonical lower-case skill -> years-of-experience lookup from KB + CV."""
    base_yoe = max(1, int(kb.preferences.total_years_experience or 1))
    skill_map: dict[str, int] = {}
    for raw_skill in kb.approved_skills:
        for part in re.split(r"[/,]+", raw_skill):
            s = part.strip().lower()
            if s:
                skill_map[s] = base_yoe
    # Common aliases derived from approved skills
    if "spring" in skill_map or "springboot" in skill_map or "spring security" in skill_map:
        skill_map.setdefault("spring boot", base_yoe)
        skill_map.setdefault("spring", base_yoe)
        skill_map.setdefault("java", base_yoe)
    if "postgresql" in skill_map or "sql" in skill_map:
        skill_map.setdefault("sql", base_yoe)
        skill_map.setdefault("postgres", base_yoe)
        skill_map.setdefault("postgresql", base_yoe)
    if "rest apis" in skill_map:
        skill_map.setdefault("rest", base_yoe)
        skill_map.setdefault("api", base_yoe)
    if "ci/cd" in skill_map or "ci" in skill_map:
        skill_map.setdefault("ci/cd", base_yoe)
        skill_map.setdefault("cicd", base_yoe)

    # Also detect any extra well-known tech tokens present in CV text
    cv_l = (cv_text or "").lower()
    for extra in (
        "java", "python", "typescript", "javascript", "docker", "kubernetes",
        "aws", "gcp", "azure", "linux", "git", "sql", "postgresql", "mysql",
        "mongodb", "redis", "kafka", "react", "fastapi", "django", "hibernate",
        "maven", "gradle", "microservices", "playwright", "selenium",
    ):
        if extra not in skill_map and re.search(rf"\b{re.escape(extra)}\b", cv_l):
            skill_map[extra] = max(1, base_yoe)
    return skill_map


def match_best_option(desired: str, options: list[str]) -> str | None:
    """Match a desired canonical value against a list of `<select>` options."""
    if not desired or not options:
        return None
    valid_opts = [o.strip() for o in options if o.strip() and not _PLACEHOLDER_SELECT_RE.match(o.strip())]
    if not valid_opts:
        return None

    des_l = desired.strip().lower()
    # 1. Exact match
    for opt in valid_opts:
        if opt.lower() == des_l:
            return opt
    # 2. Yes / No multilingual synonym match
    if des_l in _YES_SYNONYMS:
        for opt in valid_opts:
            if opt.lower() in _YES_SYNONYMS or opt.lower().startswith("yes"):
                return opt
    if des_l in _NO_SYNONYMS:
        for opt in valid_opts:
            if opt.lower() in _NO_SYNONYMS or opt.lower().startswith("no"):
                return opt
    # 3. Decline / EEO match
    if any(d in des_l for d in _DECLINE_SYNONYMS):
        for opt in valid_opts:
            if any(d in opt.lower() for d in _DECLINE_SYNONYMS):
                return opt
    # 4. Substring match (e.g. "Romania" -> "Romania (+40)" or "+40" -> "Romania (+40)")
    for opt in valid_opts:
        opt_l = opt.lower()
        if des_l in opt_l or opt_l in des_l:
            return opt
    return None


@dataclass
class FieldResolution:
    field_id: str
    action: str  # "fill" | "select" | "click" | "upload_cv" | "skip"
    value: str = ""
    source: str = "rule"  # "rule" | "qa_memory" | "laya"


@dataclass
class StepResolutionResult:
    resolved: list[FieldResolution] = field(default_factory=list)
    unresolved_ids: list[str] = field(default_factory=list)
    qa_memory_hits: int = 0
    rule_hits: int = 0
    laya_hits: int = 0


class LocalFieldResolver:
    """Resolves form fields locally via canonical rules, per-skill YoE, QAMemory, and Laya CPU."""

    def __init__(
        self,
        *,
        candidate_kb: CandidateKB,
        repo: Repository | None = None,
        laya_decider: Any | None = None,
    ) -> None:
        self.kb = candidate_kb
        self.repo = repo
        self.laya_decider = laya_decider
        self._qa_cache: list[tuple[str, str, str]] | None = None  # (q_norm, input_kind, answer)

    def _load_qa_cache(self) -> list[tuple[str, str, str]]:
        if self._qa_cache is not None:
            return self._qa_cache
        if self.repo is None:
            self._qa_cache = []
            return self._qa_cache
        try:
            rows = self.repo.list_qa_memory(limit=500)
            self._qa_cache = [(r.question_norm, r.input_kind, r.answer) for r in rows if r.answer]
        except Exception:
            self._qa_cache = []
        return self._qa_cache

    def _lookup_qa_memory(self, label: str, input_kind: str) -> str | None:
        q_norm = normalize_question_key(label)
        if not q_norm or len(q_norm) < 4:
            return None
        cache = self._load_qa_cache()
        # 1. Exact normalized match
        for cached_norm, cached_kind, ans in cache:
            if cached_norm == q_norm and (cached_kind == input_kind or input_kind == "text"):
                return ans
        # 2. High-overlap token similarity (>= 0.86)
        best_ans: str | None = None
        best_sim = 0.0
        for cached_norm, cached_kind, ans in cache:
            if cached_kind != input_kind and input_kind in {"select", "radio", "checkbox"}:
                continue
            sim = _token_jaccard(q_norm, cached_norm)
            if sim >= 0.86 and sim > best_sim:
                best_sim = sim
                best_ans = ans
        return best_ans

    def learn_answer(self, *, label: str, input_kind: str, answer: str, source: str = "llm") -> None:
        """Persist a reusable LLM answer into QAMemory (ignoring company-specific essays)."""
        if self.repo is None or not label or not answer:
            return
        if _COMPANY_SPECIFIC_RE.search(label):
            return
        if len(answer) > 220:
            return
        q_norm = normalize_question_key(label)
        if not q_norm or len(q_norm) < 4:
            return
        try:
            self.repo.upsert_qa_memory(
                question_norm=q_norm,
                question_raw=label[:500],
                answer=answer,
                input_kind=input_kind,
                source=source,
            )
            self._qa_cache = None  # invalidate in-memory cache
        except Exception:
            pass

    def _canonical_value_for_field(
        self,
        *,
        label: str,
        name: str,
        placeholder: str,
        input_type: str,
        skill_yoe: dict[str, int],
    ) -> str | None:
        p = self.kb.personal
        wa = self.kb.work_authorization
        pref = self.kb.preferences
        lbl_l = f"{label} {name} {placeholder}".lower()

        # 1. Personal identity & contact
        if "email" in lbl_l or input_type == "email":
            return p.email or None
        if any(k in lbl_l for k in ("country code", "phone code", "dial code", "prefix")):
            cc, _ = split_phone_number(p.phone)
            return cc or p.country or None
        if any(k in lbl_l for k in ("phone", "telefon", "mobil", "mobile")) or input_type == "tel":
            cc, local_num = split_phone_number(p.phone)
            # If placeholder looks like a local number without '+', return local_num
            if placeholder and not placeholder.strip().startswith("+") and cc and local_num:
                return local_num
            return p.phone or None
        if any(k in lbl_l for k in ("first name", "given name", "prenume")):
            return p.first_name or None
        if any(k in lbl_l for k in ("last name", "family name", "surname", "nume de familie")):
            return p.last_name or None
        if any(k in lbl_l for k in ("full name", "your name", "nume complet")) or name.lower() == "name":
            return p.full_name or f"{p.first_name} {p.last_name}".strip() or None
        if any(k in lbl_l for k in ("postal", "zip code", "cod po")):
            return p.postal_code or "000000"
        if any(k in lbl_l for k in ("city", "oraș", "oras", "location", "locaț", "locat")):
            return p.city or None
        if any(k in lbl_l for k in ("state", "province", "județ", "judet", "region")):
            return p.state or p.city or None
        if any(k in lbl_l for k in ("country", "țară", "tara")) and "code" not in lbl_l:
            return p.country or None
        if "linkedin" in lbl_l:
            return p.linkedin_url or None
        if "github" in lbl_l:
            return p.github_url or p.linkedin_url or None
        if any(k in lbl_l for k in ("portfolio", "website", "personal site")):
            return p.portfolio_url or p.github_url or p.linkedin_url or None

        # 2. Work authorization / sponsorship / relocation / remote
        if any(k in lbl_l for k in ("sponsorship", "visa sponsor", "require visa")):
            return "Yes" if wa.requires_sponsorship else "No"
        if any(k in lbl_l for k in ("authorized to work", "legally authorized", "eligible to work", "right to work", "work permit")):
            return "Yes" if wa.authorized_to_work else "No"
        if any(k in lbl_l for k in ("relocat", "mutare", "relocare")):
            return "Yes" if pref.willing_to_relocate else "No"
        if any(k in lbl_l for k in ("notice period", "preaviz", "when can you start", "earliest start", "availability")):
            if input_type == "number":
                return str(pref.notice_period_days)
            return pref.earliest_start_date or f"{pref.notice_period_days} days"

        # 3. Salary / Compensation
        if any(k in lbl_l for k in ("salary", "compensation", "pay expectation", "salariu", "remunera")):
            if pref.desired_salary_usd > 0:
                if "month" in lbl_l or "lunar" in lbl_l:
                    return str(max(1000, pref.desired_salary_usd // 12))
                return str(pref.desired_salary_usd)

        # 4. Years of experience (per-skill OR total)
        if _YOE_QUESTION_RE.search(lbl_l) or ("years" in lbl_l and input_type == "number"):
            # Check if a specific skill is mentioned in the question
            for skill_name, yrs in sorted(skill_yoe.items(), key=lambda kv: len(kv[0]), reverse=True):
                if re.search(rf"\b{re.escape(skill_name)}\b", lbl_l):
                    return str(yrs)
            # If question asks about a known unapproved/absent tech skill (e.g. Swift, Rust, C++), answer "0"
            for absent_skill in ("swift", "objective-c", "flutter", "ruby", "scala", "rust", "c++", "php", "salesforce", "sap", "cobol"):
                if absent_skill not in skill_yoe and re.search(rf"\b{re.escape(absent_skill)}\b", lbl_l):
                    return "0"
            return str(max(0, int(pref.total_years_experience)))

        # 5. EEO / Demographics
        if any(k in lbl_l for k in ("gender", "sex", "pronoun", "race", "ethnicity", "veteran", "disability", "hispanic", "latino")):
            std = self.kb.lookup_standard_answer(label)
            return std or "Decline to self-identify"

        # 6. CandidateKB standard_answers table
        std_ans = self.kb.lookup_standard_answer(label)
        if std_ans:
            return std_ans

        return None

    def resolve_step(
        self,
        *,
        fields: list[Any],
        validation_errors: list[str],
        cv_text: str = "",
    ) -> StepResolutionResult:
        """Resolve as many fields as possible locally. Fields that fail or have errors stay unresolved."""
        res = StepResolutionResult()
        skill_yoe = extract_skill_yoe_map(self.kb, cv_text)
        err_blob = " ".join(validation_errors).lower()

        for f in fields:
            fid: str = f.field_id
            tag: str = (f.tag or "").lower()
            inp_type: str = (f.input_type or "").lower()
            label: str = f.label or ""
            name: str = f.name or ""
            placeholder: str = f.placeholder or ""
            required: bool = bool(f.required)
            checked: bool = bool(f.checked)
            current_val: str = (f.current_value or "").strip()
            options: list[str] = list(f.options or [])
            lbl_l = f"{label} {name} {placeholder}".lower()

            # Check if this specific field is referenced by a validation error
            field_has_error = bool(
                validation_errors
                and (
                    (label and label.lower()[:20] in err_blob)
                    or (required and not current_val)
                )
            )

            # 1. File uploads
            if inp_type == "file":
                if any(k in lbl_l for k in ("cover", "scrisoare", "motiva")):
                    if required:
                        res.unresolved_ids.append(fid)
                    else:
                        res.resolved.append(FieldResolution(fid, "skip", source="rule"))
                        res.rule_hits += 1
                else:
                    res.resolved.append(FieldResolution(fid, "upload_cv", source="rule"))
                    res.rule_hits += 1
                continue

            # 2. Checkboxes & Radios
            if inp_type in {"checkbox", "radio", "switch"}:
                if checked and not field_has_error:
                    res.resolved.append(FieldResolution(fid, "skip", source="rule"))
                    res.rule_hits += 1
                    continue
                if _MARKETING_RE.search(lbl_l) and not required:
                    res.resolved.append(FieldResolution(fid, "skip", source="rule"))
                    res.rule_hits += 1
                    continue
                if inp_type in {"checkbox", "switch"} and _CONSENT_RE.search(lbl_l):
                    res.resolved.append(FieldResolution(fid, "click", value="checked", source="rule"))
                    res.rule_hits += 1
                    continue
                # Radio option matching (e.g. "Are you authorized to work? — Option: Yes")
                if inp_type == "radio" and "option:" in lbl_l:
                    q_part, opt_part = label.rsplit("Option:", 1)
                    opt_l = opt_part.strip().lower()
                    ans = self._canonical_value_for_field(
                        label=q_part,
                        name=name,
                        placeholder=placeholder,
                        input_type=inp_type,
                        skill_yoe=skill_yoe,
                    )
                    src = "rule"
                    if ans is None:
                        ans = self._lookup_qa_memory(q_part, "radio")
                        src = "qa_memory"
                    if ans is not None:
                        ans_l = ans.strip().lower()
                        should_click = (
                            ans_l == opt_l
                            or (ans_l in _YES_SYNONYMS and opt_l in _YES_SYNONYMS)
                            or (ans_l in _NO_SYNONYMS and opt_l in _NO_SYNONYMS)
                            or (ans_l in opt_l and len(ans_l) >= 3)
                        )
                        res.resolved.append(
                            FieldResolution(
                                fid,
                                "click" if should_click else "skip",
                                value=opt_part.strip() if should_click else "",
                                source=src,
                            )
                        )
                        if src == "qa_memory":
                            res.qa_memory_hits += 1
                        else:
                            res.rule_hits += 1
                        continue
                if not required:
                    res.resolved.append(FieldResolution(fid, "skip", source="rule"))
                    res.rule_hits += 1
                    continue
                res.unresolved_ids.append(fid)
                continue

            # 3. Native <select> or custom dropdown
            if tag == "select" or getattr(f, "widget_kind", "") == "custom_dropdown":
                if (
                    current_val
                    and not _PLACEHOLDER_SELECT_RE.match(current_val)
                    and not field_has_error
                ):
                    res.resolved.append(FieldResolution(fid, "skip", source="rule"))
                    res.rule_hits += 1
                    continue
                ans = self._canonical_value_for_field(
                    label=label,
                    name=name,
                    placeholder=placeholder,
                    input_type=inp_type,
                    skill_yoe=skill_yoe,
                )
                src = "rule"
                if ans is None:
                    ans = self._lookup_qa_memory(label, "select")
                    src = "qa_memory"
                if ans is not None:
                    matched_opt = match_best_option(ans, options) if options else ans
                    if matched_opt:
                        res.resolved.append(
                            FieldResolution(fid, "select", value=matched_opt, source=src)
                        )
                        if src == "qa_memory":
                            res.qa_memory_hits += 1
                        else:
                            res.rule_hits += 1
                        continue
                if not required:
                    res.resolved.append(FieldResolution(fid, "skip", source="rule"))
                    res.rule_hits += 1
                    continue
                res.unresolved_ids.append(fid)
                continue

            # 4. Text / Email / Tel / Number / Textarea / Contenteditable
            if current_val and not field_has_error:
                res.resolved.append(FieldResolution(fid, "skip", source="rule"))
                res.rule_hits += 1
                continue

            ans = self._canonical_value_for_field(
                label=label,
                name=name,
                placeholder=placeholder,
                input_type=inp_type,
                skill_yoe=skill_yoe,
            )
            src = "rule"
            if ans is None:
                ans = self._lookup_qa_memory(label, "text")
                src = "qa_memory"

            if ans is not None:
                if inp_type == "number":
                    digits = re.findall(r"\d+", ans)
                    ans = digits[0] if digits else "0"
                res.resolved.append(FieldResolution(fid, "fill", value=ans, source=src))
                if src == "qa_memory":
                    res.qa_memory_hits += 1
                else:
                    res.rule_hits += 1
                continue

            if not required:
                res.resolved.append(FieldResolution(fid, "skip", source="rule"))
                res.rule_hits += 1
                continue

            res.unresolved_ids.append(fid)

        return res
