"""Tests for .docx Master CV parsing (paragraphs + tables), Gemini keyword tailoring, and verification."""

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
    doc.add_paragraph("Backend engineer building reliable Java and Python services.")
    doc.add_paragraph("Technical Skills")
    doc.add_paragraph("Java, Python, SQL, Docker, FastAPI")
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
    assert "Backend engineer building reliable Java and Python services." in editable_texts
    assert "Java, Python, SQL, Docker, FastAPI" in editable_texts
    assert "- Built distributed ETL pipelines in Python processing 5M events/day." in editable_texts

    # Protected lines must NOT be editable
    assert "Alex Candidate" in parsed.protected_lines
    assert "Acme Corp — Senior Software Engineer (2022 - 2026)" in parsed.protected_lines
    assert "B.S. Computer Science, State University (2018)" in parsed.protected_lines


def test_parse_docx_extracts_blocks_inside_word_tables(tmp_path: Path) -> None:
    doc = Document()
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).paragraphs[0].text = "Alex Candidate"
    table.cell(0, 1).paragraphs[0].text = "Competențe"
    table.cell(0, 1).add_paragraph("Java, Spring, SQL")
    table.cell(1, 0).paragraphs[0].text = "Experiență profesională"
    table.cell(1, 0).add_paragraph("Endava — Java Developer (2021 - Prezent)")
    table.cell(1, 0).add_paragraph("Developed high-throughput REST APIs and background workers for banking clients.")
    cv_path = tmp_path / "table_cv.docx"
    doc.save(str(cv_path))

    parsed = parse_docx_cv(cv_path)
    editable_texts = [b.text for b in parsed.blocks]
    assert "Java, Spring, SQL" in editable_texts
    assert (
        "Developed high-throughput REST APIs and background workers for banking clients."
        in editable_texts
    )
    assert "Endava — Java Developer (2021 - Prezent)" in parsed.protected_lines


def test_verifier_rejects_invented_years_and_protected_blocks(tmp_path: Path) -> None:
    cv_path = _build_sample_cv(tmp_path / "master.docx")
    parsed = parse_docx_cv(cv_path)
    summary_id = next(b.block_id for b in parsed.blocks if b.section == "summary")

    result = verify_tailored_replacements(
        parsed,
        {
            "p:0": "Fake Name",
            summary_id: "Engineer since 1999 building Python APIs.",
        },
    )
    assert not result.passed
    assert "p:0" in result.rejected_ids
    assert summary_id in result.rejected_ids


def test_tailor_service_applies_keyword_edits_in_place(tmp_path: Path) -> None:
    cv_path = _build_sample_cv(tmp_path / "master.docx")
    parsed = parse_docx_cv(cv_path)
    summary_id = next(b.block_id for b in parsed.blocks if b.section == "summary")

    plan = TailorPlan(
        fit_score=88,
        fit_reasoning="Strong Java & FastAPI match.",
        keywords_emphasized=["Spring Boot", "Microservices"],
        edits=[
            ParagraphEdit(
                block_id=summary_id,
                new_text="Backend engineer specializing in Spring Boot microservices and FastAPI.",
            ),
            ParagraphEdit(block_id="p:0", new_text="Hacked Name"),
        ],
    )
    service = CVTailorService(
        llm=FakeLLM(plan),
        candidate_kb=CandidateKB(approved_skills=["Java", "Spring Boot", "FastAPI"]),
        output_dir=tmp_path / "out",
    )
    artifact = service.tailor_for_job(
        master_docx_path=cv_path,
        job_id="12345",
        company="Stripe",
        role_title="Backend Engineer",
        job_description="Looking for Spring Boot microservices engineers.",
        render_pdf=False,
        parsed_cv=parsed,
    )

    assert artifact.fit_score == 88
    assert len(artifact.warnings) == 1
    out_doc = Document(str(artifact.docx_path))
    assert out_doc.paragraphs[0].text == "Alex Candidate"
    assert "Spring Boot microservices" in out_doc.paragraphs[3].text
