"""Tests for Phase 1 (Easy Apply multi-shadow/iframe modal + blocker fixes) and Phase 2 (LocalFieldResolver + Gmail Stage-0 + Fit escalation)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import async_playwright

from jobhunter.apply.adaptive_agent import (
    AdaptiveDOMFormAgent,
    ButtonDescriptor,
    FieldAction,
    FormFieldDescriptor,
    FormFillPlan,
    detect_human_blocker,
)
from jobhunter.apply.easy_apply import WAIT_EASY_MODAL_JS, _is_easy_modal_ready
from jobhunter.apply.field_resolver import LocalFieldResolver, extract_skill_yoe_map
from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.apply.universal_ui.dom_graph import extract_multiframe_snapshot
from jobhunter.config import (
    CandidateKB,
    CandidatePersonal,
    CandidatePreferences,
    CandidateWorkAuth,
)
from jobhunter.fit.engine import HybridFitEngine
from jobhunter.fit.laya_decider import LayaJobFitDecision
from jobhunter.gmail.classifier import EmailCategory, EmailClassification, EmailClassifier


def _kb() -> CandidateKB:
    return CandidateKB(
        personal=CandidatePersonal(
            first_name="Robert",
            last_name="Popa",
            full_name="Robert Popa",
            email="robert@example.com",
            phone="+40728922213",
            city="Bucharest",
            country="Romania",
            linkedin_url="https://www.linkedin.com/in/poparf",
        ),
        work_authorization=CandidateWorkAuth(
            authorized_to_work=True,
            requires_sponsorship=False,
        ),
        preferences=CandidatePreferences(
            desired_salary_usd=60000,
            notice_period_days=14,
            earliest_start_date="2 weeks",
            willing_to_relocate=False,
            total_years_experience=2,
        ),
        approved_skills=["Java", "Spring Boot", "Python", "Docker", "PostgreSQL"],
        standard_answers={"how did you hear about": "LinkedIn"},
    )


@pytest.mark.asyncio
async def test_easy_apply_finds_second_shadow_host_modal() -> None:
    html = """
    <html><body>
      <div data-testid="interop-shadowdom" id="host1"></div>
      <div data-testid="interop-shadowdom" id="host2"></div>
      <script>
        // First host is an unrelated messaging/toast shadow root with NO dialog
        const r1 = document.getElementById('host1').attachShadow({ mode: 'open' });
        r1.innerHTML = '<div class="msg-overlay">Messaging</div>';

        // Second host holds the actual Easy Apply dialog
        const r2 = document.getElementById('host2').attachShadow({ mode: 'open' });
        r2.innerHTML = `
          <div role="dialog" style="width:520px;height:420px;background:#fff;">
            <h2>Easy Apply</h2>
            <label for="em">Email *</label>
            <input id="em" type="email" required style="width:200px;height:28px;" />
            <button type="button" style="width:100px;height:32px;">Next</button>
          </div>
        `;
      </script>
    </body></html>
    """
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(html)

        assert await page.evaluate(WAIT_EASY_MODAL_JS) is True
        snap = await extract_multiframe_snapshot(page, scope_to_modal=True)
        assert snap.modal_found is True
        assert len(snap.fields) == 1
        assert snap.fields[0]["input_type"] == "email"
        assert len(snap.buttons) == 1
        assert snap.buttons[0]["text"] == "Next"
        await browser.close()


@pytest.mark.asyncio
async def test_easy_apply_finds_iframe_modal() -> None:
    iframe_html = """
    <html><body>
      <div role="dialog" style="width:480px;height:360px;">
        <label for="ph">Phone *</label>
        <input id="ph" type="tel" required style="width:200px;height:28px;" />
        <button type="button" style="width:120px;height:32px;">Submit application</button>
      </div>
    </body></html>
    """.replace('"', "&quot;").replace("\n", " ")
    outer = f'<html><body><iframe srcdoc="{iframe_html}" width="600" height="500"></iframe></body></html>'

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(outer)
        await page.wait_for_timeout(200)

        assert await _is_easy_modal_ready(page) is True
        snap = await extract_multiframe_snapshot(page, scope_to_modal=True)
        assert snap.modal_found is True
        assert any(f["input_type"] == "tel" for f in snap.fields)
        await browser.close()


@pytest.mark.asyncio
async def test_detect_human_blocker_ignores_passive_recaptcha_v3_and_header_signin() -> None:
    # Realistic Greenhouse/Lever page: passive data-sitekey + header "Sign in" + open form
    html = """
    <html><body>
      <header><a href="/login">Sign in to apply faster</a></header>
      <div class="g-recaptcha" data-sitekey="6LcPassiveV3Key" style="width:0;height:0;display:none;"></div>
      <form>
        <input name="first_name" style="width:200px;height:24px;" />
        <input name="last_name" style="width:200px;height:24px;" />
        <input name="email" type="email" style="width:200px;height:24px;" />
        <input type="file" name="resume" />
      </form>
    </body></html>
    """
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(html)

        assert await detect_human_blocker(page) == ""
        await browser.close()


@pytest.mark.asyncio
async def test_detect_human_blocker_catches_visible_captcha_challenge() -> None:
    html = """
    <html><body>
      <iframe src="https://www.google.com/recaptcha/api2/bframe?k=abc" style="width:400px;height:500px;"></iframe>
    </body></html>
    """
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(html)

        blocker = await detect_human_blocker(page)
        assert "CAPTCHA" in blocker
        await browser.close()


def test_local_field_resolver_handles_full_standard_step_with_zero_llm_calls(tmp_path: Path) -> None:
    class _ForbiddenLLM:
        def generate_json(self, **kwargs: Any) -> Any:
            raise AssertionError("Cloud LLM should NOT be called for standard fields!")

    kb = _kb()
    agent = AdaptiveDOMFormAgent(
        llm=_ForbiddenLLM(),  # type: ignore[arg-type]
        candidate_kb=kb,
        rate_limiter=RateLimiter(
            daily_cap=10,
            min_action_delay_sec=0.0,
            max_action_delay_sec=0.0,
            min_between_apps_sec=0,
            max_between_apps_sec=0,
        ),
        screenshot_dir=tmp_path,
    )

    fields = [
        FormFieldDescriptor(field_id="f0_0", tag="input", input_type="text", label="First Name *", required=True),
        FormFieldDescriptor(field_id="f0_1", tag="input", input_type="email", label="Email *", required=True),
        FormFieldDescriptor(field_id="f0_2", tag="input", input_type="number", label="How many years of Java experience do you have? *", required=True),
        FormFieldDescriptor(field_id="f0_3", tag="select", label="Country *", required=True, options=["Select...", "Germany", "Romania (+40)"]),
        FormFieldDescriptor(field_id="f0_4", tag="input", input_type="radio", label="Will you now or in the future require sponsorship? — Option: Yes", required=True),
        FormFieldDescriptor(field_id="f0_5", tag="input", input_type="radio", label="Will you now or in the future require sponsorship? — Option: No", required=True),
        FormFieldDescriptor(field_id="f0_6", tag="input", input_type="checkbox", label="I agree to the GDPR Privacy Policy *", required=True),
        FormFieldDescriptor(field_id="f0_7", tag="input", input_type="file", label="Upload Resume / CV", required=True),
    ]
    buttons = [ButtonDescriptor(button_id="f0_b0", text="Submit application")]

    plan = agent._build_fill_plan(
        company="Acme",
        role_title="Java Developer",
        fields=fields,
        buttons=buttons,
        validation_errors=[],
        cv_summary_text="Java Spring Boot developer with 2 years experience.",
    )
    actions_by_id = {a.field_id: a for a in plan.actions}
    assert actions_by_id["f0_0"].value == "Robert"
    assert actions_by_id["f0_1"].value == "robert@example.com"
    assert actions_by_id["f0_2"].value == "2"
    assert actions_by_id["f0_3"].action == "select"
    assert actions_by_id["f0_3"].value == "Romania (+40)"
    assert actions_by_id["f0_4"].action == "skip"
    assert actions_by_id["f0_5"].action == "click"
    assert actions_by_id["f0_6"].action == "click"
    assert actions_by_id["f0_7"].action == "upload_cv"
    assert plan.is_final_submit is True


def test_partial_resolution_sends_only_unresolved_field_to_llm(tmp_path: Path) -> None:
    captured_field_ids: list[str] = []

    class _CountingLLM:
        def generate_json(self, *, prompt: str, **kwargs: Any) -> FormFillPlan:
            assert "f0_0" not in prompt  # First Name already resolved locally!
            assert "f0_1" in prompt      # Novel essay question sent to LLM
            captured_field_ids.append("f0_1")
            return FormFillPlan(
                actions=[FieldAction(field_id="f0_1", action="fill", value="I enjoy distributed systems.")],
            )

    agent = AdaptiveDOMFormAgent(
        llm=_CountingLLM(),  # type: ignore[arg-type]
        candidate_kb=_kb(),
        rate_limiter=RateLimiter(
            daily_cap=10,
            min_action_delay_sec=0.0,
            max_action_delay_sec=0.0,
            min_between_apps_sec=0,
            max_between_apps_sec=0,
        ),
        screenshot_dir=tmp_path,
    )
    fields = [
        FormFieldDescriptor(field_id="f0_0", tag="input", input_type="text", label="First Name *", required=True),
        FormFieldDescriptor(field_id="f0_1", tag="textarea", label="Why do you want to join Acme? *", required=True),
    ]
    buttons = [ButtonDescriptor(button_id="f0_b0", text="Next")]

    plan = agent._build_fill_plan(
        company="Acme",
        role_title="Backend Engineer",
        fields=fields,
        buttons=buttons,
        validation_errors=[],
        cv_summary_text="Java developer",
    )
    assert captured_field_ids == ["f0_1"]
    by_id = {a.field_id: a for a in plan.actions}
    assert by_id["f0_0"].value == "Robert"
    assert by_id["f0_1"].value == "I enjoy distributed systems."
    assert plan.next_button_id == "f0_b0"


def test_gmail_stage0_prefilter_saves_llm_calls_and_preserves_interviews() -> None:
    llm_calls = 0

    class _MockLLM:
        def generate_json(self, **kwargs: Any) -> EmailClassification:
            nonlocal llm_calls
            llm_calls += 1
            return EmailClassification(
                category=EmailCategory.INTERVIEW,
                company_guess="Acme",
                summary="Interview invite",
                should_alert=True,
            )

    clf = EmailClassifier(llm=_MockLLM(), alert_on_rejection=False)

    # 1. Bulk marketing newsletter -> 0 LLM calls
    r1 = clf.classify(
        sender="news@promo-shop.com",
        subject="50% off summer sale!",
        body_text="Grab your discount today.",
        headers={"List-Unsubscribe": "<mailto:unsub@promo-shop.com>"},
    )
    assert r1.category == EmailCategory.IRRELEVANT
    assert llm_calls == 0

    # 2. ATS Auto-Acknowledgement -> 0 LLM calls
    r2 = clf.classify(
        sender="no-reply@greenhouse.io",
        subject="Thank you for applying to Acme",
        body_text="We have received your application for Backend Engineer.",
    )
    assert r2.category == EmailCategory.AUTO_RECEIPT
    assert llm_calls == 0

    # 3. Unambiguous rejection -> 0 LLM calls
    r3 = clf.classify(
        sender="talent@acme.com",
        subject="Update on your application",
        body_text="Unfortunately we have decided not to move forward with your application at this time.",
    )
    assert r3.category == EmailCategory.REJECTED
    assert llm_calls == 0

    # 4. Interview invite -> MUST escalate to LLM for deadline/summary
    r4 = clf.classify(
        sender="recruiter@acme.com",
        subject="Interview invitation - Backend Engineer",
        body_text="Please pick a slot on Calendly for your technical interview.",
    )
    assert r4.category == EmailCategory.INTERVIEW
    assert r4.should_alert is True
    assert llm_calls == 1


def test_hybrid_fit_engine_tight_escalation_band() -> None:
    gemini_calls = 0

    class _FakeLaya:
        model_name = "multilingual"

        def evaluate_job_fit(self, state: dict[str, Any]) -> LayaJobFitDecision:
            # Produces a clear ~88 score (well above min_fit_score=70 + margin=5)
            return LayaJobFitDecision(
                available=True,
                no_hard_blocker_prob=0.95,
                stack_score_norm=1.0,
                seniority_choice="matched",
                apply_prob=0.92,
                confidence=0.84,
                route="review",  # Even if route=="review", outside 65..75 band should NOT call Gemini
            )

    def _gemini(*_args: Any) -> tuple[int, str]:
        nonlocal gemini_calls
        gemini_calls += 1
        return 85, "Strong match"

    engine = HybridFitEngine(
        candidate_kb=_kb(),
        laya_decider=_FakeLaya(),  # type: ignore[arg-type]
        gemini_scorer=_gemini,
        mode="hybrid_laya",
        escalate_to_gemini=True,
        min_fit_score=70,
        escalation_margin=5,
    )
    dec = engine.score_job(
        company="Acme",
        role_title="Java Backend Developer",
        job_description="We need Java, Spring Boot, PostgreSQL, Docker, Python.",
        cv_text="Java Spring Boot PostgreSQL Docker Python engineer.",
    )
    assert dec.fit_score >= 76
    assert gemini_calls == 0
    assert dec.source == "hybrid_laya"


def test_extract_skill_yoe_map() -> None:
    smap = extract_skill_yoe_map(_kb(), "Built REST APIs with Java and Docker")
    assert smap["java"] == 2
    assert smap["docker"] == 2
    assert smap["spring boot"] == 2
