"""Tier 2 Gemini-powered Adaptive DOM Form Agent for unknown external ATS portals."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from playwright.async_api import Page
from pydantic import BaseModel, Field

from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.config import CandidateKB

logger = logging.getLogger(__name__)


class StructuredLLM(Protocol):
    def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> BaseModel: ...


class FormFieldDescriptor(BaseModel):
    field_id: str
    tag: str
    input_type: str = ""
    label: str = ""
    name: str = ""
    placeholder: str = ""
    required: bool = False
    options: list[str] = Field(default_factory=list)
    current_value: str = ""


class FieldAction(BaseModel):
    field_id: str
    action: Literal["fill", "select", "click", "upload_cv", "skip", "unanswerable"]
    value: str = ""
    reason: str = ""


class FormFillPlan(BaseModel):
    actions: list[FieldAction] = Field(default_factory=list)
    next_button_text: str = ""
    is_final_submit: bool = False


@dataclass
class ApplyOutcome:
    success: bool
    dry_run: bool = False
    platform: str = "Custom ATS"
    blocker_reason: str = ""
    drafted_answers: dict[str, str] = field(default_factory=dict)
    screenshot_path: str = ""


CAPTCHA_SELECTORS = (
    "iframe[src*='recaptcha']",
    "iframe[src*='hcaptcha']",
    "iframe[src*='turnstile']",
    "div.g-recaptcha",
    "div.cf-turnstile",
    "[data-sitekey]",
)

ACCOUNT_WALL_MARKERS = (
    "create an account",
    "sign in to apply",
    "verify your email",
    "enter verification code",
    "myworkdayjobs.com/en-us/login",
)

CONFIRMATION_MARKERS = (
    "application submitted",
    "application received",
    "thank you for applying",
    "thanks for applying",
    "we have received your application",
    "successfully submitted",
)

EXTRACT_FIELDS_JS = """
() => {
  const results = [];
  const controls = document.querySelectorAll(
    'input:not([type="hidden"]), textarea, select, [role="combobox"], [role="radio"]'
  );
  let idx = 0;
  for (const el of controls) {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0 && el.type !== 'file') continue;
    const fid = 'jh_field_' + (idx++);
    el.setAttribute('data-jh-id', fid);

    let label = el.getAttribute('aria-label') || '';
    if (!label && el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl) label = lbl.innerText.trim();
    }
    if (!label) {
      const parentLabel = el.closest('label');
      if (parentLabel) label = parentLabel.innerText.trim();
    }
    const options = el.tagName === 'SELECT'
      ? Array.from(el.options).map(o => o.text.trim()).filter(Boolean).slice(0, 30)
      : [];

    results.push({
      field_id: fid,
      tag: el.tagName.toLowerCase(),
      input_type: (el.getAttribute('type') || '').toLowerCase(),
      label: label.slice(0, 200),
      name: (el.getAttribute('name') || '').slice(0, 100),
      placeholder: (el.getAttribute('placeholder') || '').slice(0, 120),
      required: Boolean(el.required || el.getAttribute('aria-required') === 'true'),
      options,
      current_value: (el.value || '').slice(0, 120),
    });
  }
  return results.slice(0, 60);
}
"""

FORM_AGENT_SYSTEM_PROMPT = """You map job application form controls to candidate profile data.
RULES:
1. Use the provided CandidateKB and CV summary strictly—never invent personal facts, visa status, or credentials.
2. For file inputs asking for a resume/CV, set action="upload_cv".
3. For dropdowns (<select>), choose an exact string from `options` and set action="select".
4. For checkboxes/radios that should be selected (e.g. consent/terms or Yes/No), set action="click".
5. If a field already has the right `current_value`, set action="skip".
6. If a required field asks for sensitive/unknown info not present in CandidateKB (e.g. SSN, government ID, custom password), set action="unanswerable" and explain in `reason`.
7. Identify the visible button text to advance (`Next`, `Continue`, `Review`) or submit (`Submit Application`) and set `is_final_submit=true` only if that button submits the application.
"""


async def detect_human_blocker(page: Page) -> str:
    """Detect CAPTCHAs or mandatory account/OTP walls without ever attempting to bypass them."""
    for sel in CAPTCHA_SELECTORS:
        if await page.locator(sel).count() > 0:
            return f"Anti-bot / CAPTCHA gate detected ({sel}). Human action required."

    body_text = (await page.locator("body").inner_text()).lower()[:4000]
    url_l = page.url.lower()
    for marker in ACCOUNT_WALL_MARKERS:
        if marker in body_text or marker in url_l:
            return f"Account login / email verification gate detected ('{marker}')."
    return ""


async def is_submission_confirmed(page: Page) -> bool:
    body_text = (await page.locator("body").inner_text()).lower()[:4000]
    return any(marker in body_text for marker in CONFIRMATION_MARKERS)


class AdaptiveDOMFormAgent:
    """Tier 2 adaptive agent that inspects arbitrary ATS forms and fills them via Gemini."""

    def __init__(
        self,
        *,
        llm: StructuredLLM,
        candidate_kb: CandidateKB,
        rate_limiter: RateLimiter,
        screenshot_dir: Path,
        max_steps: int = 8,
    ) -> None:
        self.llm = llm
        self.candidate_kb = candidate_kb
        self.rate_limiter = rate_limiter
        self.screenshot_dir = screenshot_dir
        self.max_steps = max_steps

    async def apply(
        self,
        *,
        page: Page,
        company: str,
        role_title: str,
        cv_pdf_path: Path,
        cv_summary_text: str,
        dry_run: bool = True,
        platform_name: str = "Custom ATS",
    ) -> ApplyOutcome:
        drafted_answers: dict[str, str] = {}

        for step in range(1, self.max_steps + 1):
            blocker = await detect_human_blocker(page)
            if blocker:
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform_name,
                    blocker_reason=blocker,
                    drafted_answers=drafted_answers,
                )

            if await is_submission_confirmed(page):
                return ApplyOutcome(
                    success=True,
                    dry_run=dry_run,
                    platform=platform_name,
                    drafted_answers=drafted_answers,
                )

            raw_fields: list[dict[str, Any]] = await page.evaluate(EXTRACT_FIELDS_JS)
            fields = [FormFieldDescriptor.model_validate(f) for f in raw_fields]
            if not fields:
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform_name,
                    blocker_reason="No interactive form fields detected on external page.",
                    drafted_answers=drafted_answers,
                )

            plan = self._build_fill_plan(
                company=company,
                role_title=role_title,
                fields=fields,
                cv_summary_text=cv_summary_text,
            )

            field_by_id = {f.field_id: f for f in fields}
            unanswerable_reasons: list[str] = []

            for act in plan.actions:
                fdesc = field_by_id.get(act.field_id)
                label = (fdesc.label or fdesc.name or act.field_id) if fdesc else act.field_id

                if act.action == "unanswerable":
                    unanswerable_reasons.append(f"{label}: {act.reason or 'missing info'}")
                    continue
                if act.action == "skip":
                    continue

                locator = page.locator(f"[data-jh-id='{act.field_id}']").first
                if await locator.count() == 0:
                    continue

                try:
                    if act.action == "upload_cv":
                        await locator.set_input_files(str(cv_pdf_path))
                    elif act.action == "fill":
                        await locator.fill(act.value)
                        drafted_answers[label] = act.value
                    elif act.action == "select":
                        await locator.select_option(label=act.value)
                        drafted_answers[label] = act.value
                    elif act.action == "click":
                        await locator.click()
                        drafted_answers[label] = act.value or "selected"
                except Exception as exc:
                    logger.debug("Field %s (%s) action failed: %s", act.field_id, label, exc)

            if unanswerable_reasons:
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform_name,
                    blocker_reason="Unanswerable required fields: " + "; ".join(unanswerable_reasons),
                    drafted_answers=drafted_answers,
                )

            if plan.is_final_submit and dry_run:
                shot = self.screenshot_dir / f"dry_run_{company[:20]}_{step}.png"
                await page.screenshot(path=str(shot), full_page=True)
                return ApplyOutcome(
                    success=True,
                    dry_run=True,
                    platform=platform_name,
                    drafted_answers=drafted_answers,
                    screenshot_path=str(shot),
                )

            if not plan.next_button_text:
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform_name,
                    blocker_reason=f"Could not identify Next/Submit button on step {step}.",
                    drafted_answers=drafted_answers,
                )

            btn = page.get_by_role("button", name=plan.next_button_text, exact=False).first
            if await btn.count() == 0:
                btn = page.locator(f"input[type='submit'], button:has-text('{plan.next_button_text}')").first
            if await btn.count() == 0:
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform_name,
                    blocker_reason=f"Button '{plan.next_button_text}' not clickable on step {step}.",
                    drafted_answers=drafted_answers,
                )

            await btn.click()
            await self.rate_limiter.human_pause()

            if plan.is_final_submit:
                if await is_submission_confirmed(page):
                    return ApplyOutcome(
                        success=True,
                        dry_run=False,
                        platform=platform_name,
                        drafted_answers=drafted_answers,
                    )

        return ApplyOutcome(
            success=False,
            dry_run=dry_run,
            platform=platform_name,
            blocker_reason=f"Exceeded max wizard steps ({self.max_steps}) without confirmation.",
            drafted_answers=drafted_answers,
        )

    def _build_fill_plan(
        self,
        *,
        company: str,
        role_title: str,
        fields: list[FormFieldDescriptor],
        cv_summary_text: str,
    ) -> FormFillPlan:
        payload = {
            "company": company,
            "role_title": role_title,
            "candidate_kb": self.candidate_kb.model_dump(),
            "cv_excerpt": cv_summary_text[:3000],
            "fields": [f.model_dump() for f in fields],
        }
        plan = self.llm.generate_json(
            system_instruction=FORM_AGENT_SYSTEM_PROMPT,
            prompt="Generate a FormFillPlan JSON for these fields:\n" + json.dumps(payload, indent=2),
            response_schema=FormFillPlan,
        )
        assert isinstance(plan, FormFillPlan)
        return plan
