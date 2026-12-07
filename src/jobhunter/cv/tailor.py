"""Gemini-powered ATS keyword CV tailoring service grounded in the Master .docx CV."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from jobhunter.config import CandidateKB
from jobhunter.cv.docx_parser import ParsedCV, apply_edits_to_docx, parse_docx_cv
from jobhunter.cv.pdf_renderer import convert_docx_to_pdf
from jobhunter.cv.verifier import verify_pdf_page_count, verify_tailored_replacements
from jobhunter.matching.experience_matcher import YoEEvaluation, evaluate_yoe_window

logger = logging.getLogger(__name__)


class StructuredLLM(Protocol):
    def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> BaseModel: ...


class ParagraphEdit(BaseModel):
    block_id: str
    new_text: str


SeniorityLevel = Literal["intern", "junior", "mid", "senior", "staff_plus", "unspecified"]


class TailorPlan(BaseModel):
    fit_score: int = Field(ge=0, le=100)
    fit_reasoning: str
    required_min_years: float | None = None
    required_max_years: float | None = None
    inferred_seniority: SeniorityLevel = "unspecified"
    keywords_emphasized: list[str] = Field(default_factory=list)
    edits: list[ParagraphEdit] = Field(default_factory=list)


class FitScoreOnly(BaseModel):
    fit_score: int = Field(ge=0, le=100)
    fit_reasoning: str
    required_min_years: float | None = None
    required_max_years: float | None = None
    inferred_seniority: SeniorityLevel = "unspecified"


@dataclass
class TailoredCVArtifact:
    docx_path: Path | None
    pdf_path: Path | None
    fit_score: int
    fit_reasoning: str
    keywords_emphasized: list[str]
    page_count: int
    warnings: list[str]
    required_min_years: float | None = None
    required_max_years: float | None = None
    inferred_seniority: str = "unspecified"
    experience_allowed: bool = True
    experience_reasoning: str = ""


SCORE_ONLY_INSTRUCTION = """You are a technical recruiter scoring how well a candidate's CV matches a Job Description (0-100).
Return JSON with:
- `fit_score` (0-100)
- `fit_reasoning` (concise 1-sentence explanation)
- `required_min_years` (float or null): minimum years of professional experience required for the role (ignore company age/history sentences and optional nice-to-haves)
- `required_max_years` (float or null): maximum years if a range is stated (e.g., 2-4 years -> min=2, max=4), otherwise null
- `inferred_seniority`: one of "intern", "junior", "mid", "senior", "staff_plus", "unspecified" based on title & responsibilities even if numeric years are omitted.
"""


SYSTEM_INSTRUCTION = """You are an elite ATS Resume Keyword Optimizer and Technical Recruiter.
Your mission is to score fit (0-100) and ACTIVELY ADAPT the candidate's CV blocks so the resume's
terminology, skills, and phrasing mirror the target Job Description's exact keywords.

HOW TO ADAPT THE CV:
1. Extract the top 8-15 critical technical keywords, frameworks, architectures, tools, and domain phrases from the Job Description into `keywords_emphasized`.
2. ACTIVELY REPLACE & INJECT KEYWORDS across the provided `editable_blocks`:
   - `summary` blocks: Rewrite to mirror the target role title and weave in the Job Description's primary technologies, architecture patterns, and domain keywords.
   - `skills` blocks: Reorder skills so the Job Description's required technologies appear FIRST, and replace low-relevance tools or generic terms with the exact matching keywords/synonyms from the Job Description that fit the candidate's stack (keep any "Category: ..." prefix structure intact).
   - `experience` & `projects` blocks: Rewrite bullets/sentences to replace generic terms or equivalent phrasing with the EXACT keywords from the Job Description (for example, replacing generic "backend APIs / messaging / deployments / databases" with the JD's exact terms like "RESTful microservices", "event-driven pipelines", "CI/CD", etc. where consistent with the work described).
3. GUARDRAILS:
   - Only edit `block_id` values present in `editable_blocks`.
   - NEVER invent fake employers, job titles, employment calendar years (like 2021, 2024), or university degrees, and do NOT claim completely unrelated domains (e.g., do not claim fluent German or iOS Swift if nowhere in the CV/KB).
   - Keep each edited block similar in length to the original (-15% to +35%) so page count does not expand.
   - If the original `text` starts with a bullet character (`-`, `•`, `*`), keep that same leading bullet character. If it has NO leading bullet character (Word XML list), do NOT add a leading `-` or `•`.
   - Whenever `editable_blocks` is non-empty, you MUST return concrete keyword-adapting `edits` covering Summary, Skills, and the most relevant Experience bullets—NEVER return an empty `edits` array!
4. EXPERIENCE EXTRACTION:
   - Set `required_min_years` (float or null) and `required_max_years` (float or null) from the mandatory experience requirements in the Job Description (ignoring company history/age).
   - Set `inferred_seniority` ("intern", "junior", "mid", "senior", "staff_plus", or "unspecified") based on the role's title, scope, and responsibilities.
"""


def _safe_filename(text: str, max_len: int = 40) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return (cleaned or "job")[:max_len]


def prepare_master_cv_file(master_docx_path: Path, checksum: str = "") -> Path:
    """Render Master .docx to a cached PDF once per checksum (falling back to .docx if unavailable)."""
    suffix = f"_{checksum[:12]}" if checksum else ""
    cached_pdf = master_docx_path.parent / f"master_cv{suffix}.pdf"
    if cached_pdf.exists():
        return cached_pdf
    try:
        rendered = convert_docx_to_pdf(master_docx_path, master_docx_path.parent)
        if rendered != cached_pdf:
            rendered.replace(cached_pdf)
        return cached_pdf
    except RuntimeError as exc:
        logger.warning("%s Using Master .docx directly (%s).", exc, master_docx_path.name)
        return master_docx_path


class CVTailorService:
    """Scores fit, adapts CV keywords to the JD via Gemini, verifies guardrails, and renders PDF."""

    def __init__(
        self,
        llm: StructuredLLM,
        candidate_kb: CandidateKB,
        output_dir: Path,
        max_pages: int = 2,
        dev_yoe: float | None = None,
        experience_max_over: float = 2.0,
        experience_max_under: float = 2.0,
        experience_allow_unspecified: bool = True,
    ) -> None:
        self.llm = llm
        self.candidate_kb = candidate_kb
        self.output_dir = output_dir
        self.max_pages = max_pages
        self.dev_yoe = dev_yoe
        self.experience_max_over = experience_max_over
        self.experience_max_under = experience_max_under
        self.experience_allow_unspecified = experience_allow_unspecified
        self._cached_master_pages: dict[str, int] = {}
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def evaluate_llm_experience(
        self,
        *,
        req_min_years: float | None,
        req_max_years: float | None,
        inferred_seniority: str,
    ) -> YoEEvaluation:
        if self.dev_yoe is None:
            return YoEEvaluation(True, req_min_years, req_max_years, inferred_seniority, "")
        return evaluate_yoe_window(
            dev_yoe=self.dev_yoe,
            max_over=self.experience_max_over,
            max_under=self.experience_max_under,
            req_min=req_min_years,
            req_max=req_max_years,
            inferred_seniority=inferred_seniority,
            allow_unspecified=self.experience_allow_unspecified,
        )

    def score_for_job(
        self,
        *,
        company: str,
        role_title: str,
        job_description: str,
        cv_text: str,
    ) -> FitScoreOnly:
        """Fast lightweight fit score without adapting or rewriting the CV (used when ADAPT_CV=false)."""
        payload = {
            "company": company,
            "role_title": role_title,
            "job_description": job_description[:6000],
            "cv_text": cv_text[:5000],
        }
        result = self.llm.generate_json(
            system_instruction=SCORE_ONLY_INSTRUCTION,
            prompt="Score fit for this job:\n" + json.dumps(payload, ensure_ascii=False),
            response_schema=FitScoreOnly,
        )
        assert isinstance(result, FitScoreOnly)
        return result

    def _get_allowed_max_pages(self, master_docx_path: Path) -> int:
        key = str(master_docx_path.resolve())
        if key not in self._cached_master_pages:
            try:
                master_pdf = convert_docx_to_pdf(master_docx_path, self.output_dir)
                _, master_pages = verify_pdf_page_count(master_pdf, max_pages=99)
                self._cached_master_pages[key] = max(self.max_pages, master_pages)
            except Exception:
                self._cached_master_pages[key] = self.max_pages
        return self._cached_master_pages[key]

    def tailor_for_job(
        self,
        *,
        master_docx_path: Path,
        job_id: str,
        company: str,
        role_title: str,
        job_description: str,
        render_pdf: bool = True,
        parsed_cv: ParsedCV | None = None,
    ) -> TailoredCVArtifact:
        cv = parsed_cv or parse_docx_cv(master_docx_path)
        logger.debug("Parsed Master CV into %d editable block(s).", len(cv.blocks))

        payload = {
            "company": company,
            "role_title": role_title,
            "job_description": job_description[:7000],
            "candidate_approved_skills": self.candidate_kb.approved_skills,
            "editable_blocks": [b.model_dump() for b in cv.blocks],
        }
        prompt = (
            "Adapt the candidate's CV blocks by replacing/aligning keywords to match this "
            "Job Description and return a JSON TailorPlan:\n"
            + json.dumps(payload, indent=2, ensure_ascii=False)
        )

        plan = self.llm.generate_json(
            system_instruction=SYSTEM_INSTRUCTION,
            prompt=prompt,
            response_schema=TailorPlan,
        )
        assert isinstance(plan, TailorPlan)

        yoe_eval = self.evaluate_llm_experience(
            req_min_years=plan.required_min_years,
            req_max_years=plan.required_max_years,
            inferred_seniority=plan.inferred_seniority,
        )
        if not yoe_eval.allowed:
            logger.info(
                "Stage-2 YoE mismatch for %s — %s: %s",
                company,
                role_title,
                yoe_eval.reason,
            )
            return TailoredCVArtifact(
                docx_path=None,
                pdf_path=None,
                fit_score=plan.fit_score,
                fit_reasoning=plan.fit_reasoning,
                keywords_emphasized=plan.keywords_emphasized,
                page_count=0,
                warnings=[],
                required_min_years=yoe_eval.req_min_years,
                required_max_years=yoe_eval.req_max_years,
                inferred_seniority=yoe_eval.inferred_seniority,
                experience_allowed=False,
                experience_reasoning=yoe_eval.reason,
            )

        proposed = {
            edit.block_id: edit.new_text
            for edit in plan.edits
            if edit.new_text.strip()
        }
        verification = verify_tailored_replacements(cv, proposed)
        rejected = set(verification.rejected_ids)
        safe_replacements = {
            bid: txt for bid, txt in proposed.items() if bid not in rejected
        }

        logger.info(
            "CV Tailoring for %s: adapted %d/%d blocks (fit_score=%d, keywords: %s)",
            company,
            len(safe_replacements),
            len(cv.blocks),
            plan.fit_score,
            ", ".join(plan.keywords_emphasized[:8]) or "none",
        )
        for w in verification.warnings:
            logger.debug("CV verifier note: %s", w)

        stem = f"{_safe_filename(company)}_{_safe_filename(role_title)}_{_safe_filename(job_id, 20)}"
        out_docx = self.output_dir / f"{stem}.docx"
        apply_edits_to_docx(master_docx_path, out_docx, safe_replacements)

        pdf_path: Path | None = None
        page_count = 1
        warnings = list(verification.warnings)

        if render_pdf:
            allowed_pages = self._get_allowed_max_pages(master_docx_path)
            try:
                pdf_path = convert_docx_to_pdf(out_docx, self.output_dir)
                within_limit, page_count = verify_pdf_page_count(pdf_path, max_pages=allowed_pages)
                if not within_limit:
                    warnings.append(
                        f"Tailored PDF exceeded {allowed_pages} pages ({page_count}); "
                        "keeping only Summary & Skills adaptations."
                    )
                    compact_ids = {
                        b.block_id for b in cv.blocks if b.section in {"summary", "skills"}
                    }
                    compact_edits = {
                        bid: txt for bid, txt in safe_replacements.items() if bid in compact_ids
                    }
                    apply_edits_to_docx(master_docx_path, out_docx, compact_edits)
                    pdf_path = convert_docx_to_pdf(out_docx, self.output_dir)
                    _, page_count = verify_pdf_page_count(pdf_path, max_pages=allowed_pages)
            except RuntimeError as exc:
                logger.warning(
                    "%s Falling back to attaching tailored .docx directly (%s).",
                    exc,
                    out_docx.name,
                )
                warnings.append(str(exc))
                pdf_path = out_docx

        return TailoredCVArtifact(
            docx_path=out_docx,
            pdf_path=pdf_path,
            fit_score=plan.fit_score,
            fit_reasoning=plan.fit_reasoning,
            keywords_emphasized=plan.keywords_emphasized,
            page_count=page_count,
            warnings=warnings,
            required_min_years=yoe_eval.req_min_years,
            required_max_years=yoe_eval.req_max_years,
            inferred_seniority=yoe_eval.inferred_seniority,
            experience_allowed=True,
            experience_reasoning=yoe_eval.reason,
        )
