"""Tests for multilingual YoE extraction, asymmetric experience window, and Stage-2 LLM integration."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from pydantic import BaseModel

from jobhunter.config import CandidateKB, Settings
from jobhunter.cv.tailor import CVTailorService, TailorPlan
from jobhunter.matching.experience_matcher import (
    evaluate_static_experience_filter,
    evaluate_yoe_window,
    extract_explicit_yoe_range,
)


def test_extract_explicit_yoe_english_and_romanian() -> None:
    assert extract_explicit_yoe_range("We require 3-5 years of experience in Java.") == (3.0, 5.0)
    assert extract_explicit_yoe_range("Minimum 4 ani de experiență în dezvoltare software.") == (4.0, None)
    assert extract_explicit_yoe_range("At least 6+ years of professional experience building APIs.") == (6.0, None)
    assert extract_explicit_yoe_range("2 la 4 ani de experienta cu Spring Boot.") == (2.0, 4.0)


def test_extract_ignores_company_history_boilerplate() -> None:
    jd = (
        "For over 25 years, Acme Bank has delivered financial services across Europe. "
        "Founded 18 years ago in Bucharest, we are growing our engineering team. "
        "Requirements: 2+ years of experience in Python or Java."
    )
    assert extract_explicit_yoe_range(jd) == (2.0, None)


def test_asymmetric_yoe_window_boundaries() -> None:
    # 2 YoE developer with +/- 2 tolerance -> accepts 0..4, rejects 5+
    assert evaluate_yoe_window(dev_yoe=2, tolerance=2, req_min=0, req_max=2).allowed is True
    assert evaluate_yoe_window(dev_yoe=2, tolerance=2, req_min=3, req_max=4).allowed is True
    assert evaluate_yoe_window(dev_yoe=2, tolerance=2, req_min=4, req_max=None).allowed is True
    res_high = evaluate_yoe_window(dev_yoe=2, tolerance=2, req_min=5, req_max=None)
    assert res_high.allowed is False
    assert "exceeds" in res_high.reason

    # 6 YoE developer with +/- 2 tolerance -> accepts 4..8, rejects 0-2 Junior and 9+
    assert evaluate_yoe_window(dev_yoe=6, tolerance=2, req_min=4, req_max=6).allowed is True
    assert evaluate_yoe_window(dev_yoe=6, tolerance=2, req_min=8, req_max=None).allowed is True
    res_low = evaluate_yoe_window(dev_yoe=6, tolerance=2, req_min=0, req_max=2)
    assert res_low.allowed is False
    assert "below" in res_low.reason


def test_inferred_seniority_fallback_when_no_numbers() -> None:
    # 2 YoE +/- 2 -> max 4 -> rejects inferred "senior" (~5+ yrs) and "staff_plus" (~8+ yrs)
    assert evaluate_yoe_window(
        dev_yoe=2, tolerance=2, req_min=None, req_max=None, inferred_seniority="mid"
    ).allowed is True
    assert evaluate_yoe_window(
        dev_yoe=2, tolerance=2, req_min=None, req_max=None, inferred_seniority="senior"
    ).allowed is False

    # 6 YoE +/- 2 -> min 4 -> rejects inferred "junior" (<=2.5 yrs)
    assert evaluate_yoe_window(
        dev_yoe=6, tolerance=2, req_min=None, req_max=None, inferred_seniority="junior"
    ).allowed is False


def test_stage1_static_experience_filter() -> None:
    ok = evaluate_static_experience_filter(
        role_title="Java Backend Developer",
        job_description="Looking for a developer with 1-3 years of experience with Spring Boot.",
        dev_yoe=2,
        tolerance=2,
    )
    assert ok.allowed is True

    too_senior = evaluate_static_experience_filter(
        role_title="Staff Java Engineer",
        job_description="Design distributed systems at scale.",
        dev_yoe=2,
        tolerance=2,
    )
    assert too_senior.allowed is False

    ro_too_senior = evaluate_static_experience_filter(
        role_title="Backend Developer",
        job_description="Cerinte: minim 6 ani de experienta in Java si microservicii.",
        dev_yoe=2,
        tolerance=2,
    )
    assert ro_too_senior.allowed is False


def test_env_developer_years_experience_overrides_kb() -> None:
    kb = CandidateKB()
    kb.preferences.total_years_experience = 2
    s_default = Settings(developer_years_experience=None)
    assert s_default.effective_years_experience(kb) == 2.0
    s_override = Settings(developer_years_experience=4.0, experience_tolerance_years=1.0)
    assert s_override.effective_years_experience(kb) == 4.0
    assert s_override.effective_max_over_years() == 1.0


def test_stage2_tailor_service_blocks_llm_inferred_senior_role(tmp_path: Path) -> None:
    class _FakeLLM:
        def generate_json(
            self, *, system_instruction: str, prompt: str, response_schema: type[BaseModel]
        ) -> BaseModel:
            return TailorPlan(
                fit_score=82,
                fit_reasoning="Good stack match",
                required_min_years=None,
                required_max_years=None,
                inferred_seniority="senior",
                keywords_emphasized=["Java"],
                edits=[],
            )

    doc = Document()
    doc.add_paragraph("Alex Dev")
    doc.add_paragraph("Summary")
    doc.add_paragraph("Java backend developer.")
    cv_path = tmp_path / "cv.docx"
    doc.save(str(cv_path))

    svc = CVTailorService(
        llm=_FakeLLM(),
        candidate_kb=CandidateKB(),
        output_dir=tmp_path / "out",
        dev_yoe=2.0,
        experience_max_over=2.0,
        experience_max_under=2.0,
    )
    artifact = svc.tailor_for_job(
        master_docx_path=cv_path,
        job_id="job-1",
        company="Acme",
        role_title="Backend Engineer",
        job_description="Lead architecture across 5 teams.",
        render_pdf=False,
    )
    assert artifact.experience_allowed is False
    assert artifact.docx_path is None
