"""Gemini-powered CV tailoring service grounded strictly in the Master .docx CV."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from jobhunter.config import CandidateKB
from jobhunter.cv.docx_parser import ParsedCV, apply_edits_to_docx, parse_docx_cv
from jobhunter.cv.pdf_renderer import convert_docx_to_pdf
from jobhunter.cv.verifier import verify_pdf_page_count, verify_tailored_replacements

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
    paragraph_index: int
    new_text: str


class TailorPlan(BaseModel):
    fit_score: int = Field(ge=0, le=100)
    fit_reasoning: str
    keywords_emphasized: list[str] = Field(default_factory=list)
    edits: list[ParagraphEdit] = Field(default_factory=list)


@dataclass
class TailoredCVArtifact:
    docx_path: Path
    pdf_path: Path | None
    fit_score: int
    fit_reasoning: str
    keywords_emphasized: list[str]
    page_count: int
    warnings: list[str]


SYSTEM_INSTRUCTION = """You are an expert technical recruiter and ATS resume editor.
Your job is to score how well a candidate's CV matches a Job Description and propose targeted,
honest edits to specific editable paragraphs (Summary, Skills, Experience/Project bullets).

STRICT RULES:
1. NEVER fabricate employers, job titles, dates, degrees, metrics, or skills not supported by the CV or Approved Skills list.
2. Only edit paragraph indices explicitly listed in `editable_blocks`.
3. Keep each edited paragraph roughly the same length as the original (never exceed +30% length) so page count stays compact.
4. Preserve bullet prefixes if the original paragraph starts with a bullet character.
5. Prioritize aligning phrasing and skill ordering with the Job Description's exact terminology.
"""


def _safe_filename(text: str, max_len: int = 40) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return (cleaned or "job")[:max_len]


class CVTailorService:
    """Scores fit, tailors the Master .docx CV via Gemini, verifies facts, and renders PDF."""

    def __init__(
        self,
        llm: StructuredLLM,
        candidate_kb: CandidateKB,
        output_dir: Path,
        max_pages: int = 2,
    ) -> None:
        self.llm = llm
        self.candidate_kb = candidate_kb
        self.output_dir = output_dir
        self.max_pages = max_pages
        self.output_dir.mkdir(parents=True, exist_ok=True)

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

        payload = {
            "company": company,
            "role_title": role_title,
            "job_description": job_description[:8000],
            "approved_skills": self.candidate_kb.approved_skills,
            "editable_blocks": [b.model_dump() for b in cv.blocks],
        }
        prompt = (
            "Analyze the Job Description against the candidate's editable CV blocks and return "
            "a JSON TailorPlan:\n"
            + json.dumps(payload, indent=2)
        )

        plan = self.llm.generate_json(
            system_instruction=SYSTEM_INSTRUCTION,
            prompt=prompt,
            response_schema=TailorPlan,
        )
        assert isinstance(plan, TailorPlan)

        proposed = {edit.paragraph_index: edit.new_text for edit in plan.edits}
        verification = verify_tailored_replacements(cv, proposed)
        safe_replacements = {
            idx: txt
            for idx, txt in proposed.items()
            if idx not in set(verification.rejected_indices)
        }

        stem = f"{_safe_filename(company)}_{_safe_filename(role_title)}_{_safe_filename(job_id, 20)}"
        out_docx = self.output_dir / f"{stem}.docx"
        apply_edits_to_docx(master_docx_path, out_docx, safe_replacements)

        pdf_path: Path | None = None
        page_count = 1
        warnings = list(verification.warnings)

        if render_pdf:
            try:
                pdf_path = convert_docx_to_pdf(out_docx, self.output_dir)
                within_limit, page_count = verify_pdf_page_count(pdf_path, max_pages=self.max_pages)
                if not within_limit:
                    warnings.append(
                        f"Tailored PDF exceeded {self.max_pages} pages ({page_count}); "
                        "falling back to unmodified Master CV."
                    )
                    apply_edits_to_docx(master_docx_path, out_docx, {})
                    pdf_path = convert_docx_to_pdf(out_docx, self.output_dir)
                    _, page_count = verify_pdf_page_count(pdf_path, max_pages=self.max_pages)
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
        )
