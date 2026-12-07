"""Tests for .docx Master CV parsing, Gemini tailoring, and factuality verification."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from pydantic import BaseModel

from jobhunter.config import CandidateKB
from jobhunter.cv.docx_parser import parse_docx_cv
from jobhunter.cv.tailor import CVTailorService, ParagraphEdit, TailorPlan
from jobhunter.cv.verifier import verify_tailored_replacements


class FakeLLM:
    def __init__(self, plan: TailorPlan) -> None:
        self.plan = plan

    def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> BaseModel:
        return self.plan


def _build_sample_cv(path: Path) -> Path:
    doc = Document()
    doc.add_paragraph("Alex Candidate")
    doc.add_paragraph("alex@example.com | San Francisco, CA")
    doc.add_paragraph("Professional Summary")
    doc.add_paragraph("Backend engineer building reliable Python services.")
    doc.add_paragraph("Technical Skills")
    doc.add_paragraph("Python, SQL, Docker, FastAPI")
    doc.add_paragraph("Work Experience")
    doc.add_paragraph("Acme Corp — Senior Software Engineer (2022 - 2026)")
    doc.add_paragraph("- Built distributed ETL pipelines in Python processing 5M events/day.")
    doc.add_paragraph("Education")
    doc.add_paragraph("B.S. Computer Science, State University (2018)")
    doc.save(str(path))
    return path


def test_parse_docx_protects_header_employers_and_education(tmp_path: Path) -> None:
    cv_path = _build_sample_cv(tmp_path / "master.docx")
    parsed = parse_docx_cv(cv_path)

    editable_texts = [b.text for b in parsed.blocks]
    assert "Backend engineer building reliable Python services." in editable_texts
    assert "Python, SQL, Docker, FastAPI" in editable_texts
    assert "- Built distributed ETL pipelines in Python processing 5M events/day." in editable_texts

    # Protected lines must NOT be editable
    assert "Alex Candidate" in parsed.protected_lines
    assert "Acme Corp — Senior Software Engineer (2022 - 2026)" in parsed.protected_lines
    assert "B.S. Computer Science, State University (2018)" in parsed.protected_lines


def test_verifier_rejects_invented_years_and_protected_indices(tmp_path: Path) -> None:
    cv_path = _build_sample_cv(tmp_path / "master.docx")
    parsed = parse_docx_cv(cv_path)
    summary_idx = next(b.paragraph_index for b in parsed.blocks if b.section == "summary")

    result = verify_tailored_replacements(
        parsed,
        {
            0: "Fake Name",  # Protected header index
            summary_idx: "Engineer since 1999 building Python APIs.",  # Invented year 1999
        },
    )
    assert not result.passed
    assert 0 in result.rejected_indices
    assert summary_idx in result.rejected_indices


def test_tailor_service_applies_safe_edits_in_place(tmp_path: Path) -> None:
    cv_path = _build_sample_cv(tmp_path / "master.docx")
    parsed = parse_docx_cv(cv_path)
    summary_idx = next(b.paragraph_index for b in parsed.blocks if b.section == "summary")

    plan = TailorPlan(
        fit_score=88,
        fit_reasoning="Strong Python and ETL match.",
        keywords_emphasized=["FastAPI", "ETL"],
        edits=[
            ParagraphEdit(
                paragraph_index=summary_idx,
                new_text="Backend engineer specializing in high-throughput Python & FastAPI services.",
            ),
            # Attempted bad edit on protected index 0 should be filtered out
            ParagraphEdit(paragraph_index=0, new_text="Hacked Name"),
        ],
    )
    service = CVTailorService(
        llm=FakeLLM(plan),
        candidate_kb=CandidateKB(approved_skills=["Python", "FastAPI", "Docker"]),
        output_dir=tmp_path / "out",
    )
    artifact = service.tailor_for_job(
        master_docx_path=cv_path,
        job_id="12345",
        company="Stripe",
        role_title="Backend Engineer",
        job_description="Looking for Python and FastAPI backend engineers.",
        render_pdf=False,
        parsed_cv=parsed,
    )

    assert artifact.fit_score == 88
    assert len(artifact.warnings) == 1  # Protected index 0 rejected
    out_doc = Document(str(artifact.docx_path))
    assert out_doc.paragraphs[0].text == "Alex Candidate"
    assert "FastAPI" in out_doc.paragraphs[summary_idx].text
