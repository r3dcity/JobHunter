"""Playwright integration tests for the 4-layer Hybrid Universal UI Application Agent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import async_playwright
from pydantic import BaseModel

from jobhunter.apply.adaptive_agent import (
    AdaptiveDOMFormAgent,
    FormFillPlan,
)
from jobhunter.apply.ats_router import ExternalATSRouter
from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.apply.universal_ui.dom_graph import extract_multiframe_snapshot
from jobhunter.apply.universal_ui.page_navigator import navigate_to_application_form
from jobhunter.apply.universal_ui.vision_som import (
    VisionActionPlan,
    VisionMarkAction,
    execute_vision_som_step,
)
from jobhunter.apply.universal_ui.widget_primitives import (
    fill_custom_dropdown,
    split_phone_number,
    upload_file_universal,
)
from jobhunter.config import CandidateKB, CandidatePersonal


def _sample_kb() -> CandidateKB:
    return CandidateKB(
        personal=CandidatePersonal(
            first_name="Robert",
            last_name="Popa",
            full_name="Robert Popa",
            email="robert@example.com",
            phone="+40728922213",
            city="Bucharest",
            country="Romania",
        )
    )


def test_split_phone_number() -> None:
    assert split_phone_number("+40 728-922-213") == ("+40", "728922213")
    assert split_phone_number("0728922213") == ("", "0728922213")


@pytest.mark.asyncio
async def test_layer0_cookie_dismiss_and_landing_to_form_navigation() -> None:
    html = """
    <html><body>
      <div id="cookie-modal" role="dialog">
        <p>We use cookies for GDPR consent.</p>
        <button id="onetrust-accept-btn-handler" onclick="document.getElementById('cookie-modal').remove()">Accept All</button>
      </div>
      <main id="job-desc">
        <h1>Java Backend Developer</h1>
        <p>Great role in Bucharest.</p>
        <button id="apply-btn" onclick="
          document.getElementById('job-desc').style.display='none';
          document.getElementById('apply-form').style.display='block';
        ">Apply for this job</button>
      </main>
      <form id="apply-form" style="display:none">
        <label for="fn">First Name</label><input id="fn" name="first_name" required />
        <label for="em">Email</label><input id="em" type="email" name="email" required />
        <button type="submit">Submit application</button>
      </form>
    </body></html>
    """
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(html)

        active = await navigate_to_application_form(page)
        assert active is page
        assert await page.locator("#cookie-modal").count() == 0
        assert await page.locator("#apply-form").is_visible()

        await browser.close()


@pytest.mark.asyncio
async def test_layer1_iframe_piercing_and_layer2_custom_widgets(tmp_path: Path) -> None:
    dummy_pdf = tmp_path / "cv.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n%%EOF")

    iframe_html = """
    <html><body>
      <form>
        <label for="email">Email *</label>
        <input id="email" type="email" required />

        <div id="work-auth-wrapper">
          <label>Authorized to work in EU? *</label>
          <div id="custom-dd" role="combobox" aria-label="Authorized to work in EU?" tabindex="0"
               style="width:180px;height:30px;border:1px solid #333;"
               onclick="document.getElementById('dd-menu').style.display='block'">Select...</div>
          <div id="dd-menu" role="listbox" style="display:none">
            <div role="option" onclick="document.getElementById('custom-dd').innerText='Yes';document.getElementById('dd-menu').style.display='none';">Yes</div>
            <div role="option" onclick="document.getElementById('custom-dd').innerText='No';document.getElementById('dd-menu').style.display='none';">No</div>
          </div>
        </div>

        <input id="hidden-cv" type="file" style="display:none" />
        <button type="button" id="dropzone-btn" onclick="document.getElementById('hidden-cv').click()">Upload Resume / CV</button>

        <button type="submit">Submit application</button>
      </form>
    </body></html>
    """
    escaped_iframe = iframe_html.replace('"', "&quot;").replace("\n", " ")
    outer_html = f"""
    <html><body>
      <h1>Careers Portal</h1>
      <iframe id="grnhse_iframe" srcdoc="{escaped_iframe}" width="800" height="600"></iframe>
    </body></html>
    """

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(outer_html)
        await page.wait_for_timeout(300)

        snap = await extract_multiframe_snapshot(page, scope_to_modal=False)
        # Should discover fields inside the iframe with prefix f1_
        iframe_fields = [f for f in snap.fields if f["field_id"].startswith("f1_")]
        assert len(iframe_fields) >= 2
        custom_dd = next(f for f in iframe_fields if f["widget_kind"] == "custom_dropdown")
        assert custom_dd["field_id"].startswith("f1_")

        child_frame = snap.frame_by_prefix["f1_"]
        dd_loc = child_frame.locator(f"[data-jh-id='{custom_dd['field_id']}']").first
        ok_dd = await fill_custom_dropdown(child_frame, page, dd_loc, "Yes")
        assert ok_dd is True
        assert (await dd_loc.inner_text()).strip() == "Yes"

        # Universal file upload via hidden input inside iframe
        dz_loc = child_frame.locator("#dropzone-btn").first
        ok_up = await upload_file_universal(child_frame, page, dz_loc, dummy_pdf)
        assert ok_up is True
        uploaded_name = await child_frame.locator("#hidden-cv").evaluate("el => el.files[0]?.name || ''")
        assert uploaded_name == "cv.pdf"

        await browser.close()


@pytest.mark.asyncio
async def test_layer3_vision_som_fallback_and_badge_cleanup(tmp_path: Path) -> None:
    dummy_pdf = tmp_path / "cv.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n%%EOF")

    class _FakeMultimodalLLM:
        def __init__(self) -> None:
            self.called_with_image = False

        def generate_json(
            self, *, system_instruction: str, prompt: str, response_schema: type[BaseModel]
        ) -> BaseModel:
            return FormFillPlan(actions=[])

        def generate_multimodal_json(
            self,
            *,
            system_instruction: str,
            prompt: str,
            image_bytes: bytes,
            mime_type: str = "image/jpeg",
            response_schema: type[BaseModel],
        ) -> BaseModel:
            self.called_with_image = len(image_bytes) > 100
            return VisionActionPlan(
                is_human_blocker=False,
                is_confirmation_page=False,
                is_final_submit=True,
                actions=[
                    VisionMarkAction(mark_id=1, action="click", value="", reason="Click custom submit"),
                ],
            )

    html = """
    <html><body>
      <div id="custom-widget" tabindex="0" style="width:160px;height:40px;background:#0a0;color:#fff;"
           onclick="document.body.innerHTML='<h1>Application submitted! Thank you for applying.</h1>'">
        Send Application
      </div>
    </body></html>
    """
    fake_llm = _FakeMultimodalLLM()
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(html)

        plan, executed = await execute_vision_som_step(
            page=page,
            llm=fake_llm,
            candidate_kb=_sample_kb(),
            company="Acme",
            role_title="Java Dev",
            cv_pdf_path=dummy_pdf,
            dry_run=False,
        )
        assert fake_llm.called_with_image is True
        assert plan.is_final_submit is True
        assert executed == 1
        # Overlay badges must be cleanly removed
        assert await page.locator("#jh-som-overlay-root").count() == 0
        assert "application submitted" in (await page.inner_text("body")).lower()

        await browser.close()


@pytest.mark.asyncio
async def test_router_halts_safely_on_captcha_gate(tmp_path: Path) -> None:
    dummy_pdf = tmp_path / "cv.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n%%EOF")

    class _NeverCalledLLM:
        def generate_json(self, **kwargs: Any) -> BaseModel:
            raise AssertionError("LLM must not be called on CAPTCHA gate")

    html = """
    <html><body>
      <form>
        <input name="email" type="email" />
        <div class="cf-turnstile" data-sitekey="abc123"></div>
        <button type="submit">Submit</button>
      </form>
    </body></html>
    """
    kb = _sample_kb()
    agent = AdaptiveDOMFormAgent(
        llm=_NeverCalledLLM(),
        candidate_kb=kb,
        rate_limiter=RateLimiter(min_action_delay_sec=0.01, max_action_delay_sec=0.02),
        screenshot_dir=tmp_path,
    )
    router = ExternalATSRouter(candidate_kb=kb, adaptive_agent=agent)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(html)

        outcome = await router.apply_external(
            page=page,
            company="BlockedCo",
            role_title="Engineer",
            cv_pdf_path=dummy_pdf,
            cv_summary_text="Java dev",
            dry_run=True,
        )
        assert outcome.success is False
        assert "CAPTCHA" in outcome.blocker_reason

        await browser.close()
