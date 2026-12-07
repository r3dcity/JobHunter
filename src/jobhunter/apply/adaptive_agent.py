"""Tier 2 Gemini-powered Adaptive DOM Form Agent for LinkedIn Easy Apply (Shadow DOM + Classic) & external ATS portals."""

from __future__ import annotations

import asyncio
import json
import logging
import re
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
    is_autocomplete: bool = False
    checked: bool = False
    options: list[str] = Field(default_factory=list)
    current_value: str = ""


class ButtonDescriptor(BaseModel):
    button_id: str
    text: str = ""
    aria_label: str = ""


class FieldAction(BaseModel):
    field_id: str
    action: Literal["fill", "select", "click", "upload_cv", "skip", "unanswerable"]
    value: str = ""
    reason: str = ""


class FormFillPlan(BaseModel):
    actions: list[FieldAction] = Field(default_factory=list)
    next_button_id: str = ""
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
    "your application was sent",
    "application sent",
    "application submitted",
    "application received",
    "thank you for applying",
    "thanks for applying",
    "we have received your application",
    "successfully submitted",
    "candidatura dvs. a fost trimis",
    "candidatura a fost trimis",
    "aplicația a fost trimis",
    "aplicatia a fost trimis",
    "vă mulțumim pentru candidatur",
)

EXTRACT_SNAPSHOT_JS = """
(scopeToModal) => {
  const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();

  // Collect roots (piercing open Shadow DOMs such as LinkedIn's interop-shadowdom)
  const getModalRoot = () => {
    const shadowHost = document.querySelector('[data-testid="interop-shadowdom"]');
    if (shadowHost && shadowHost.shadowRoot) {
      const sDialog = shadowHost.shadowRoot.querySelector('[role="dialog"], [role="alertdialog"]');
      if (sDialog) {
        const r = sDialog.getBoundingClientRect();
        if (r.width >= 100 && r.height >= 100) return sDialog;
      }
    }
    const classicModal =
      document.querySelector('.artdeco-modal.jobs-easy-apply-modal') ||
      document.querySelector('[class*="jobs-easy-apply-modal"]') ||
      document.querySelector('.artdeco-modal[role="dialog"]') ||
      document.querySelector('[role="dialog"]');
    return classicModal || null;
  };

  let rootContainer = null;
  if (scopeToModal) {
    rootContainer = getModalRoot();
    if (!rootContainer) {
      return { modal_found: false, fields: [], buttons: [], errors: [] };
    }
  } else {
    rootContainer = document;
  }

  const queryAllDeep = (root, selector) => {
    const out = [];
    const visit = (node) => {
      if (!node) return;
      if (node.querySelectorAll) {
        out.push(...node.querySelectorAll(selector));
        const all = node.querySelectorAll('*');
        for (const el of all) {
          if (el.shadowRoot) visit(el.shadowRoot);
        }
      }
    };
    visit(root);
    return out;
  };

  const findLabelForControl = (el) => {
    const rootNode = el.getRootNode && el.getRootNode();
    const docOrShadow = (rootNode && rootNode.querySelector) ? rootNode : document;

    let optionLabel = el.getAttribute('aria-label') || '';
    let labelEl = null;
    if (el.id) {
      try {
        labelEl = docOrShadow.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      } catch {}
    }
    if (!labelEl) labelEl = el.closest('label');
    if (labelEl) {
      optionLabel = clean(labelEl.innerText || labelEl.textContent) || optionLabel;
    }
    if (!optionLabel && el.getAttribute('aria-labelledby')) {
      const ids = el.getAttribute('aria-labelledby').split(/\\s+/);
      const parts = ids
        .map((id) => docOrShadow.querySelector ? docOrShadow.querySelector(`#${CSS.escape(id)}`) : null)
        .filter(Boolean)
        .map((n) => clean(n.innerText || n.textContent));
      if (parts.length) optionLabel = parts.join(' ');
    }

    // Prepend <fieldset><legend> or parent question container text for radios/checkboxes/inputs
    let groupQuestion = '';
    const fieldset = el.closest('fieldset');
    if (fieldset) {
      const legend = fieldset.querySelector('legend');
      if (legend) groupQuestion = clean(legend.innerText || legend.textContent);
    }
    if (!groupQuestion && !optionLabel) {
      const wrapper = el.closest('[class*="form-element"], [class*="form-component"], div');
      const nearbyLbl = wrapper ? wrapper.querySelector('label, [class*="label"]') : null;
      if (nearbyLbl) optionLabel = clean(nearbyLbl.innerText || nearbyLbl.textContent);
    }

    let combined = optionLabel;
    if (groupQuestion && optionLabel && !optionLabel.toLowerCase().includes(groupQuestion.toLowerCase())) {
      combined = `${groupQuestion} — Option: ${optionLabel}`;
    } else if (groupQuestion && !optionLabel) {
      combined = groupQuestion;
    }
    return { labelText: combined.slice(0, 240), labelEl };
  };

  const fields = [];
  const rawControls = queryAllDeep(
    rootContainer,
    'input:not([type="hidden"]):not([type="submit"]):not([type="button"]), textarea, select, [role="combobox"]'
  );

  let fIdx = 0;
  for (const el of rawControls) {
    // Exclude global nav / job search bars if not scoped to modal
    if (!scopeToModal && (el.closest('[class*="global-nav"]') || el.closest('[class*="jobs-search-box"]'))) {
      continue;
    }
    const type = (el.getAttribute('type') || '').toLowerCase();
    const { labelText, labelEl } = findLabelForControl(el);
    const rect = el.getBoundingClientRect();
    const labelRect = labelEl ? labelEl.getBoundingClientRect() : { width: 0, height: 0 };

    const isVisible =
      (rect.width > 0 && rect.height > 0) ||
      type === 'file' ||
      ((type === 'radio' || type === 'checkbox') && labelRect.width > 0 && labelRect.height > 0);
    if (!isVisible) continue;

    const fid = 'jh_field_' + (fIdx++);
    el.setAttribute('data-jh-id', fid);
    if (labelEl) labelEl.setAttribute('data-jh-label-id', fid);

    const options = el.tagName === 'SELECT'
      ? Array.from(el.options).map((o) => clean(o.text)).filter(Boolean).slice(0, 40)
      : [];

    const isAuto = Boolean(
      el.getAttribute('role') === 'combobox' ||
      el.getAttribute('aria-autocomplete') ||
      (el.id || '').toLowerCase().includes('typeahead') ||
      (el.className || '').toLowerCase().includes('typeahead')
    );

    fields.push({
      field_id: fid,
      tag: el.tagName.toLowerCase(),
      input_type: type,
      label: labelText,
      name: (el.getAttribute('name') || '').slice(0, 100),
      placeholder: (el.getAttribute('placeholder') || '').slice(0, 120),
      required: Boolean(el.required || el.getAttribute('aria-required') === 'true' || labelText.includes('*')),
      is_autocomplete: isAuto,
      checked: Boolean(el.checked),
      options,
      current_value: (type === 'checkbox' || type === 'radio')
        ? (el.checked ? 'checked' : 'unchecked')
        : String(el.value || '').slice(0, 120),
    });
  }

  const IGNORE_BTN_RE = /^(dismiss|close|cancel|discard|save|închide|închideți|renunț|anulare|salvați|back|înapoi)$/i;
  const buttons = [];
  const rawButtons = queryAllDeep(
    rootContainer,
    'button, input[type="submit"], [role="button"]'
  );
  let bIdx = 0;
  for (const btn of rawButtons) {
    if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
    const rect = btn.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 16) continue;
    const text = clean(btn.innerText || btn.value || btn.textContent);
    const aria = clean(btn.getAttribute('aria-label'));
    if (!text && !aria) continue;
    if (IGNORE_BTN_RE.test(text) || IGNORE_BTN_RE.test(aria)) continue;
    if ((btn.className || '').includes('artdeco-modal__dismiss')) continue;

    const bid = 'jh_btn_' + (bIdx++);
    btn.setAttribute('data-jh-btn-id', bid);
    buttons.push({
      button_id: bid,
      text: text.slice(0, 80),
      aria_label: aria.slice(0, 120),
    });
  }

  const errors = queryAllDeep(
    rootContainer,
    '.artdeco-inline-feedback--error, [role="alert"], [class*="error-message"], [class*="field-error"]'
  )
    .map((e) => clean(e.innerText || e.textContent))
    .filter((t) => t.length > 2)
    .slice(0, 10);

  return {
    modal_found: true,
    fields: fields.slice(0, 60),
    buttons: buttons.slice(0, 25),
    errors,
  };
}
"""

READ_ALL_VISIBLE_TEXT_JS = """
() => {
  let txt = (document.body?.innerText || '').slice(0, 5000);
  const shadowHost = document.querySelector('[data-testid="interop-shadowdom"]');
  if (shadowHost && shadowHost.shadowRoot) {
    txt += '\\n' + (shadowHost.shadowRoot.textContent || '').slice(0, 5000);
  }
  return txt.toLowerCase();
}
"""

FORM_AGENT_SYSTEM_PROMPT = """You map job application form controls to candidate profile data and pick the button to advance or submit.
STRICT RULES:
1. Use the provided CandidateKB and CV summary strictly—never invent personal facts, visa status, or credentials.
2. For file inputs (`input_type="file"`) asking for a resume/CV, set action="upload_cv". (Do NOT upload a CV to a Cover Letter file input unless required; skip optional cover letter file uploads.)
3. For numeric questions (e.g. `input_type="number"` or "How many years of experience..." / "Câți ani de experiență..."), set `value` to ONLY digits (e.g. `"4"` or `"0"`), NEVER words like `"4 years"`.
4. For `<select>` dropdowns, pick an EXACT string from `options` and set action="select" (ignore placeholder options like "Select an option" / "Selectați o opțiune").
5. For radio buttons or required consent checkboxes that should be selected, set action="click". Do NOT check optional "Follow company" / marketing checkboxes.
6. If a field already has a valid `current_value` (or `checked` for an already-selected radio/checkbox), set action="skip".
7. If `validation_errors` are present, fix the fields causing those errors!
8. If a required field asks for sensitive/unknown info not in CandidateKB (e.g. SSN, national ID number, account password), set action="unanswerable" and explain in `reason`.
9. From `buttons`, choose `next_button_id` (and copy its text to `next_button_text`) to advance (`Next`, `Continue`, `Review`, `Înainte`, `Continuare`, `Verificare`) or submit (`Submit application`, `Submit`, `Trimiteți candidatura`, `Trimite aplicația`). Set `is_final_submit=true` ONLY when that button submits the final application.
"""

SUBMIT_BTN_RE = re.compile(
    r"(submit\s+application|submit|send\s+application|apply\s+now|trimite[tț]i\s+candidatura|trimite\s+candidatura|trimite[tț]i\s+aplica[tț]ia|trimite)",
    re.I,
)
NEXT_BTN_RE = re.compile(
    r"(review|next|continue|save\s+and\s+continue|verificare|revizuire|[îi]nainte|continuare|continu[aă])",
    re.I,
)


async def detect_human_blocker(page: Page) -> str:
    """Detect CAPTCHAs or mandatory account/OTP walls without ever attempting to bypass them."""
    for sel in CAPTCHA_SELECTORS:
        if await page.locator(sel).count() > 0:
            return f"Anti-bot / CAPTCHA gate detected ({sel}). Human action required."

    body_text: str = await page.evaluate(READ_ALL_VISIBLE_TEXT_JS)
    url_l = page.url.lower()
    for marker in ACCOUNT_WALL_MARKERS:
        if marker in body_text or marker in url_l:
            return f"Account login / email verification gate detected ('{marker}')."
    return ""


async def is_submission_confirmed(page: Page) -> bool:
    body_text: str = await page.evaluate(READ_ALL_VISIBLE_TEXT_JS)
    return any(marker in body_text for marker in CONFIRMATION_MARKERS)


class AdaptiveDOMFormAgent:
    """Tier 2 adaptive agent supporting LinkedIn Easy Apply (Shadow DOM & Classic) and external ATS forms."""

    def __init__(
        self,
        *,
        llm: StructuredLLM,
        candidate_kb: CandidateKB,
        rate_limiter: RateLimiter,
        screenshot_dir: Path,
        max_steps: int = 10,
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
        scope_to_modal = platform_name == "LinkedIn Easy Apply"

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

            snapshot: dict[str, Any] = await page.evaluate(EXTRACT_SNAPSHOT_JS, scope_to_modal)
            if scope_to_modal and not snapshot.get("modal_found"):
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform_name,
                    blocker_reason="Easy Apply modal did not open or closed unexpectedly.",
                    drafted_answers=drafted_answers,
                )

            fields = [FormFieldDescriptor.model_validate(f) for f in snapshot.get("fields", [])]
            buttons = [ButtonDescriptor.model_validate(b) for b in snapshot.get("buttons", [])]
            errors: list[str] = snapshot.get("errors", [])

            if not fields and not buttons:
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform_name,
                    blocker_reason="No interactive form fields or action buttons detected.",
                    drafted_answers=drafted_answers,
                )

            plan = self._build_fill_plan(
                company=company,
                role_title=role_title,
                fields=fields,
                buttons=buttons,
                validation_errors=errors,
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
                        await locator.set_input_files(str(cv_pdf_path), timeout=3000)
                        drafted_answers[label] = cv_pdf_path.name
                    elif act.action == "fill":
                        await locator.fill(act.value, timeout=3000)
                        drafted_answers[label] = act.value
                        if fdesc and fdesc.is_autocomplete:
                            await self._select_autocomplete_option(page)
                    elif act.action == "select":
                        await self._select_dropdown_option(locator, act.value, fdesc)
                        drafted_answers[label] = act.value
                    elif act.action == "click":
                        await self._click_control_or_label(page, locator, act.field_id)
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

            btn_locator, btn_meta, is_final = await self._resolve_next_button(page, plan, buttons)

            if is_final and dry_run:
                safe_comp = re.sub(r"[^A-Za-z0-9]+", "_", company).strip("_")[:20] or "company"
                shot = self.screenshot_dir / f"dry_run_{safe_comp}_step{step}.png"
                await page.screenshot(path=str(shot), full_page=False)
                logger.info("Dry-run reached final submit for %s — saved screenshot %s", company, shot)
                return ApplyOutcome(
                    success=True,
                    dry_run=True,
                    platform=platform_name,
                    drafted_answers=drafted_answers,
                    screenshot_path=str(shot),
                )

            if btn_locator is None and btn_meta is None:
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform_name,
                    blocker_reason=f"Could not locate Next/Submit button on step {step}.",
                    drafted_answers=drafted_answers,
                )

            clicked_next = False
            if btn_locator is not None:
                try:
                    await btn_locator.scroll_into_view_if_needed(timeout=2500)
                    await btn_locator.click(timeout=2500)
                    clicked_next = True
                except Exception:
                    clicked_next = False

            if not clicked_next:
                target_text = (
                    (btn_meta.text or btn_meta.aria_label)
                    if btn_meta
                    else plan.next_button_text
                )
                clicked_next = await self._js_fallback_click_button(page, target_text, is_final)

            if not clicked_next:
                return ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform=platform_name,
                    blocker_reason=f"Next/Submit button could not be clicked on step {step}.",
                    drafted_answers=drafted_answers,
                )

            await self.rate_limiter.step_pause()

            if is_final:
                for _ in range(10):
                    if await is_submission_confirmed(page):
                        return ApplyOutcome(
                            success=True,
                            dry_run=False,
                            platform=platform_name,
                            drafted_answers=drafted_answers,
                        )
                    await asyncio.sleep(0.45)

        return ApplyOutcome(
            success=False,
            dry_run=dry_run,
            platform=platform_name,
            blocker_reason=f"Exceeded max wizard steps ({self.max_steps}) without confirmation.",
            drafted_answers=drafted_answers,
        )

    async def _js_fallback_click_button(self, page: Page, target_text: str, is_final: bool) -> bool:
        return bool(
            await page.evaluate(
                """
                ({ targetText, isFinal }) => {
                  const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();
                  const SUB_RE = /(submit\\s+application|submit|send\\s+application|apply\\s+now|trimite[tț]i\\s+candidatura|trimite\\s+candidatura|trimite[tț]i\\s+aplica[tț]ia|trimite)/i;
                  const NXT_RE = /(review|next|continue|verificare|revizuire|[îi]nainte|continuare|continu[aă])/i;
                  const roots = [document];
                  const sh = document.querySelector('[data-testid="interop-shadowdom"]');
                  if (sh && sh.shadowRoot) roots.unshift(sh.shadowRoot);

                  for (const r of roots) {
                    for (const b of r.querySelectorAll('button, input[type="submit"], [role="button"]')) {
                      if (b.disabled) continue;
                      const rect = b.getBoundingClientRect();
                      if (rect.width < 20 || rect.height < 16) continue;
                      const lbl = `${clean(b.innerText || b.value || b.textContent)} ${clean(b.getAttribute('aria-label'))}`;
                      if (
                        (targetText && lbl.toLowerCase().includes(targetText.toLowerCase())) ||
                        (isFinal ? SUB_RE.test(lbl) : NXT_RE.test(lbl))
                      ) {
                        b.scrollIntoView({ block: 'center' });
                        b.click();
                        return true;
                      }
                    }
                  }
                  return false;
                }
                """,
                {"targetText": target_text, "isFinal": is_final},
            )
        )

    async def _select_autocomplete_option(self, page: Page) -> None:
        await asyncio.sleep(0.4)
        option = page.locator(
            "[role='listbox'] [role='option'], "
            ".basic-typeahead__selectable, "
            ".search-typeahead-v2__hit"
        ).first
        try:
            if await option.count() > 0 and await option.is_visible():
                await option.click(timeout=2000)
                await asyncio.sleep(0.2)
        except Exception:
            pass

    async def _select_dropdown_option(
        self,
        locator: Any,
        desired: str,
        fdesc: FormFieldDescriptor | None,
    ) -> None:
        try:
            await locator.select_option(label=desired, timeout=2000)
            return
        except Exception:
            pass
        if fdesc and fdesc.options:
            desired_l = desired.lower().strip()
            for opt in fdesc.options:
                if desired_l in opt.lower() or opt.lower() in desired_l:
                    await locator.select_option(label=opt, timeout=2000)
                    return

    async def _click_control_or_label(self, page: Page, locator: Any, field_id: str) -> None:
        label_loc = page.locator(f"[data-jh-label-id='{field_id}']").first
        if await label_loc.count() > 0:
            try:
                if await label_loc.is_visible():
                    await label_loc.click(timeout=2000)
                    return
            except Exception:
                pass
        await locator.click(force=True, timeout=2500)

    async def _resolve_next_button(
        self,
        page: Page,
        plan: FormFillPlan,
        buttons: list[ButtonDescriptor],
    ) -> tuple[Any | None, ButtonDescriptor | None, bool]:
        is_final = plan.is_final_submit

        if plan.next_button_id:
            matched_meta = next((b for b in buttons if b.button_id == plan.next_button_id), None)
            if matched_meta:
                combined = f"{matched_meta.text} {matched_meta.aria_label}"
                if SUBMIT_BTN_RE.search(combined) and not NEXT_BTN_RE.search(matched_meta.text):
                    is_final = True
            by_id = page.locator(f"[data-jh-btn-id='{plan.next_button_id}']").first
            if await by_id.count() > 0:
                return by_id, matched_meta, is_final

        for b in buttons:
            combined = f"{b.text} {b.aria_label}"
            if SUBMIT_BTN_RE.search(combined) and not NEXT_BTN_RE.search(b.text):
                loc = page.locator(f"[data-jh-btn-id='{b.button_id}']").first
                return (loc if await loc.count() > 0 else None), b, True
        for b in buttons:
            combined = f"{b.text} {b.aria_label}"
            if NEXT_BTN_RE.search(combined):
                loc = page.locator(f"[data-jh-btn-id='{b.button_id}']").first
                return (loc if await loc.count() > 0 else None), b, False

        if plan.next_button_text:
            by_role = page.get_by_role("button", name=plan.next_button_text, exact=False).first
            if await by_role.count() > 0:
                return by_role, None, is_final

        return None, None, is_final

    def _try_deterministic_plan(
        self,
        fields: list[FormFieldDescriptor],
        buttons: list[ButtonDescriptor],
        validation_errors: list[str],
    ) -> FormFillPlan | None:
        """Zero-LLM fast-path for prefilled Contact Info, CV upload, and Review steps."""
        if validation_errors or not buttons:
            return None

        target_btn: ButtonDescriptor | None = None
        is_final = False
        for b in buttons:
            combined = f"{b.text} {b.aria_label}"
            if SUBMIT_BTN_RE.search(combined) and not NEXT_BTN_RE.search(b.text):
                target_btn = b
                is_final = True
                break
        if target_btn is None:
            for b in buttons:
                combined = f"{b.text} {b.aria_label}"
                if NEXT_BTN_RE.search(combined):
                    target_btn = b
                    is_final = False
                    break
        if target_btn is None:
            return None

        placeholder_select = re.compile(r"^(select|choose|selecta[tț]i|alege[tț]i|--)", re.I)
        p = self.candidate_kb.personal
        actions: list[FieldAction] = []

        for f in fields:
            lbl_l = f"{f.label} {f.name} {f.placeholder}".lower()

            if f.input_type == "file":
                if any(k in lbl_l for k in ("cover", "scrisoare", "motiva")):
                    if f.required:
                        return None
                    actions.append(FieldAction(field_id=f.field_id, action="skip"))
                else:
                    actions.append(FieldAction(field_id=f.field_id, action="upload_cv"))
                continue

            if f.input_type in {"radio", "checkbox"}:
                if f.checked:
                    actions.append(FieldAction(field_id=f.field_id, action="skip"))
                    continue
                if not f.required:
                    actions.append(FieldAction(field_id=f.field_id, action="skip"))
                    continue
                return None

            if f.tag == "select":
                if f.current_value and not placeholder_select.match(f.current_value.strip()):
                    actions.append(FieldAction(field_id=f.field_id, action="skip"))
                    continue
                if not f.required:
                    actions.append(FieldAction(field_id=f.field_id, action="skip"))
                    continue
                return None

            # Text / email / tel / number / textarea
            if f.current_value.strip():
                actions.append(FieldAction(field_id=f.field_id, action="skip"))
                continue
            if not f.required:
                actions.append(FieldAction(field_id=f.field_id, action="skip"))
                continue

            # Deterministic personal / standard KB match for empty required inputs
            val: str | None = None
            if "email" in lbl_l or f.input_type == "email":
                val = p.email
            elif any(k in lbl_l for k in ("phone", "telefon", "mobil")) or f.input_type == "tel":
                val = p.phone
            elif any(k in lbl_l for k in ("first name", "prenume")):
                val = p.first_name
            elif any(k in lbl_l for k in ("last name", "nume de familie")):
                val = p.last_name
            elif any(k in lbl_l for k in ("city", "oraș", "oras")):
                val = p.city
            elif "linkedin" in lbl_l:
                val = p.linkedin_url
            elif "github" in lbl_l:
                val = p.github_url
            else:
                val = self.candidate_kb.lookup_standard_answer(f.label)

            if not val:
                return None
            actions.append(FieldAction(field_id=f.field_id, action="fill", value=val))

        return FormFillPlan(
            actions=actions,
            next_button_id=target_btn.button_id,
            next_button_text=target_btn.text or target_btn.aria_label,
            is_final_submit=is_final,
        )

    def _build_fill_plan(
        self,
        *,
        company: str,
        role_title: str,
        fields: list[FormFieldDescriptor],
        buttons: list[ButtonDescriptor],
        validation_errors: list[str],
        cv_summary_text: str,
    ) -> FormFillPlan:
        fast = self._try_deterministic_plan(fields, buttons, validation_errors)
        if fast is not None:
            return fast

        payload = {
            "company": company,
            "role_title": role_title,
            "candidate_kb": self.candidate_kb.model_dump(),
            "cv_excerpt": cv_summary_text[:3000],
            "validation_errors": validation_errors,
            "fields": [f.model_dump() for f in fields],
            "buttons": [b.model_dump() for b in buttons],
        }
        plan = self.llm.generate_json(
            system_instruction=FORM_AGENT_SYSTEM_PROMPT,
            prompt="Generate a FormFillPlan JSON for this step:\n" + json.dumps(payload, indent=2),
            response_schema=FormFillPlan,
        )
        assert isinstance(plan, FormFillPlan)
        return plan
