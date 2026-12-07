"""Unit tests for Stage-1 constraints, Laya System-1 job fit, Laya Gmail triage, and calibration."""

from __future__ import annotations

from pydantic import BaseModel

from jobhunter.config import CandidateKB, CandidatePreferences
from jobhunter.fit.constraints import evaluate_stage1_constraints
from jobhunter.fit.engine import HybridFitEngine
from jobhunter.fit.laya_decider import LayaEmailDecision, LayaJobFitDecision
from jobhunter.gmail.classifier import EmailCategory, EmailClassification, EmailClassifier


class FakeLayaDecider:
    def __init__(
        self,
        *,
        job_fit: LayaJobFitDecision | None = None,
        email_dec: LayaEmailDecision | None = None,
    ) -> None:
        self.job_fit = job_fit or LayaJobFitDecision(available=False)
        self.email_dec = email_dec or LayaEmailDecision(available=False)
        self.job_calls = 0
        self.email_calls = 0

    def evaluate_job_fit(self, state: dict) -> LayaJobFitDecision:
        self.job_calls += 1
        return self.job_fit

    def classify_email(self, state: dict) -> LayaEmailDecision:
        self.email_calls += 1
        return self.email_dec


class FakeGeminiEmailLLM:
    def __init__(self, response: EmailClassification) -> None:
        self.response = response
        self.calls = 0

    def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> BaseModel:
        self.calls += 1
        return self.response


def test_stage1_vetoes_mandatory_unspoken_language() -> None:
    kb = CandidateKB(
        spoken_languages=["English", "Romanian"],
        approved_skills=["Java", "Spring Boot", "SQL", "Docker"],
        preferences=CandidatePreferences(total_years_experience=5),
    )
    res = evaluate_stage1_constraints(
        role_title="Senior Java Developer (German Speaker)-Romania",
        job_description="We need a fluent German Java Spring Boot engineer with Docker and SQL.",
        cv_text="Senior Java Developer with 5 years Spring Boot, SQL, Docker.",
        candidate_kb=kb,
    )
    assert res.eligible is False
    assert "German" in res.disqualifier_reason


def test_hybrid_engine_skips_gemini_on_high_confidence_laya_fit() -> None:
    kb = CandidateKB(
        spoken_languages=["English", "Romanian"],
        approved_skills=["Java", "Spring Boot", "SQL", "Docker", "Kubernetes"],
        preferences=CandidatePreferences(total_years_experience=5),
    )
    fake_laya = FakeLayaDecider(
        job_fit=LayaJobFitDecision(
            available=True,
            no_hard_blocker_prob=0.95,
            stack_score_norm=1.0,
            seniority_choice="matched",
            apply_prob=0.92,
            confidence=0.92,
            route="auto",
        )
    )
    gemini_calls = {"n": 0}

    def fake_gemini(c: str, r: str, jd: str, cv: str) -> tuple[int, str]:
        gemini_calls["n"] += 1
        return 85, "Gemini agrees"

    engine = HybridFitEngine(
        candidate_kb=kb,
        laya_decider=fake_laya,
        gemini_scorer=fake_gemini,
        mode="hybrid_laya",
        escalate_to_gemini=True,
    )
    decision = engine.score_job(
        company="Endava",
        role_title="Java Backend Developer",
        job_description="Java, Spring Boot, SQL, Docker, Kubernetes microservices.",
        cv_text="Java Backend Developer building Spring Boot, SQL, Docker, Kubernetes services.",
    )
    assert decision.eligible is True
    assert decision.source == "hybrid_laya"
    assert decision.fit_score >= 80
    assert fake_laya.job_calls == 1
    assert gemini_calls["n"] == 0


def test_hybrid_engine_escalates_borderline_laya_to_gemini() -> None:
    kb = CandidateKB(
        spoken_languages=["English"],
        approved_skills=["Java", "SQL"],
        preferences=CandidatePreferences(total_years_experience=4),
    )
    fake_laya = FakeLayaDecider(
        job_fit=LayaJobFitDecision(
            available=True,
            no_hard_blocker_prob=0.80,
            stack_score_norm=0.5,
            seniority_choice="matched",
            apply_prob=0.52,
            confidence=0.10,
            route="review",
        )
    )
    gemini_calls = {"n": 0}

    def fake_gemini(c: str, r: str, jd: str, cv: str) -> tuple[int, str]:
        gemini_calls["n"] += 1
        return 80, "Good adjacent backend fit"

    engine = HybridFitEngine(
        candidate_kb=kb,
        laya_decider=fake_laya,
        gemini_scorer=fake_gemini,
        mode="hybrid_laya",
        escalate_to_gemini=True,
    )
    decision = engine.score_job(
        company="Stripe",
        role_title="Backend Platform Engineer",
        job_description="Distributed backend systems in Java or Go with SQL.",
        cv_text="Java backend developer with SQL and REST APIs.",
    )
    assert decision.source == "laya_plus_gemini"
    assert decision.teacher_score == 80
    assert gemini_calls["n"] == 1


def test_gmail_laya_handles_irrelevant_locally_and_escalates_interview() -> None:
    llm = FakeGeminiEmailLLM(
        EmailClassification(
            category=EmailCategory.INTERVIEW,
            company_guess="Endava",
            summary="Interview invite for Tuesday at 10:00.",
            deadline="Tuesday 10:00",
            should_alert=True,
        )
    )

    # 1. Confident Irrelevant email -> handled locally by Laya with 0 Gemini calls
    laya_spam = FakeLayaDecider(
        email_dec=LayaEmailDecision(
            available=True,
            category="Irrelevant",
            confidence=0.94,
            route="auto",
        )
    )
    clf1 = EmailClassifier(llm=llm, laya_decider=laya_spam)
    res1 = clf1.classify(
        sender="newsletter@techweekly.io",
        subject="Top 10 Java tips this week",
        body_text="Read our weekly blog digest...",
    )
    assert res1.category == EmailCategory.IRRELEVANT
    assert res1.should_alert is False
    assert llm.calls == 0

    # 2. High-priority Interview email -> escalated to Gemini for exact deadline & summary
    laya_interview = FakeLayaDecider(
        email_dec=LayaEmailDecision(
            available=True,
            category="Interview",
            confidence=0.93,
            route="auto",
        )
    )
    clf2 = EmailClassifier(llm=llm, laya_decider=laya_interview)
    res2 = clf2.classify(
        sender="recruiter@endava.com",
        subject="Technical Interview Invitation",
        body_text="Can we meet Tuesday at 10:00?",
    )
    assert res2.category == EmailCategory.INTERVIEW
    assert res2.should_alert is True
    assert res2.deadline == "Tuesday 10:00"
    assert llm.calls == 1
