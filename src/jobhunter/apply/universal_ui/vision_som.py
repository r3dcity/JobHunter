"""Layer 3: Set-of-Mark (SoM) Multimodal Vision Fallback for stalled/custom web UIs."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Literal, Protocol

from playwright.async_api import Page
from pydantic import BaseModel, Field

from jobhunter.apply.universal_ui.widget_primitives import upload_file_universal
from jobhunter.config import CandidateKB

logger = logging.getLogger(__name__)


class MultimodalLLM(Protocol):
    def generate_multimodal_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        response_schema: type[BaseModel],
    ) -> BaseModel: ...


class VisionMarkAction(BaseModel):
    mark_id: int
    action: Literal["click", "fill", "upload_cv", "skip"]
    value: str = ""
    reason: str = ""


class VisionActionPlan(BaseModel):
    is_human_blocker: bool = False
    blocker_description: str = ""
    is_confirmation_page: bool = False
    is_final_submit: bool = False
    actions: list[VisionMarkAction] = Field(default_factory=list)


INJECT_SOM_BADGES_JS = """
() => {
  const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();
  const container = document.createElement('div');
  container.id = 'jh-som-overlay-root';
  container.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483647;';
  document.body.appendChild(container);

  const selectors = [
    'button', 'a', 'input:not([type="hidden"])', 'textarea', 'select',
    '[role="button"]', '[role="combobox"]', '[role="radio"]', '[role="checkbox"]',
    '[role="switch"]', '[contenteditable="true"]', '[tabindex="0"]'
  ].join(', ');

  const elements = Array.from(document.querySelectorAll(selectors));
  const catalog = [];
  let markId = 1;

  for (const el of elements) {
    if (markId > 60) break;
    const r = el.getBoundingClientRect();
    if (r.width < 12 || r.height < 12) continue;
    if (r.bottom < 0 || r.top > window.innerHeight || r.right < 0 || r.left > window.innerWidth) continue;

    el.setAttribute('data-jh-som', String(markId));

    const badge = document.createElement('div');
    badge.textContent = String(markId);
    badge.style.cssText = [
      'position:fixed',
      `left:${Math.max(0, Math.round(r.left))}px`,
      `top:${Math.max(0, Math.round(r.top))}px`,
      'background:#ff0055',
      'color:#ffffff',
      'font:bold 11px monospace',
      'padding:1px 4px',
      'border-radius:3px',
      'border:1px solid #000',
      'line-height:1.1',
    ].join(';');
    container.appendChild(badge);

    catalog.push({
      mark_id: markId,
      tag: el.tagName.toLowerCase(),
      type: el.getAttribute('type') || el.getAttribute('role') || '',
      text: clean(el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder')).slice(0, 80),
    });
    markId++;
  }
  return catalog;
}
"""

REMOVE_SOM_BADGES_JS = """
() => {
  const root = document.getElementById('jh-som-overlay-root');
  if (root) root.remove();
}
"""

VISION_SOM_SYSTEM_PROMPT = """You are a visual web application form assistant analyzing an annotated screenshot with red numbered Set-of-Mark badges [1], [2], [3]...
STRICT SAFETY RULES:
1. If you see ANY CAPTCHA (reCAPTCHA, hCaptcha, Cloudflare Turnstile, puzzle/image challenge), login/password wall, or email/SMS OTP verification gate, set `is_human_blocker=true`, describe it in `blocker_description`, and return an EMPTY `actions` list. NEVER attempt to bypass anti-bot gates.
2. If the screenshot clearly confirms the application was already submitted, set `is_confirmation_page=true` and return an empty `actions` list.
3. Otherwise, choose the minimal set of actions using `mark_id` from the badges to fill missing fields, upload the CV (`action="upload_cv"`), or click the Next/Continue/Submit button.
4. Set `is_final_submit=true` if the last click action in `actions` submits the final application.
5. Never invent personal facts not in `candidate_kb`.
"""


async def execute_vision_som_step(
    *,
    page: Page,
    llm: MultimodalLLM,
    candidate_kb: CandidateKB,
    company: str,
    role_title: str,
    cv_pdf_path: Path,
    dry_run: bool = True,
) -> tuple[VisionActionPlan, int]:
    """Run a single Set-of-Mark Multimodal Vision step. Returns (plan, actions_executed)."""
    catalog: list[dict[str, Any]] = []
    screenshot_bytes = b""
    try:
        catalog = await page.evaluate(INJECT_SOM_BADGES_JS)
        await asyncio.sleep(0.15)
        screenshot_bytes = await page.screenshot(type="jpeg", quality=75, full_page=False)
    finally:
        try:
            await page.evaluate(REMOVE_SOM_BADGES_JS)
        except Exception:
            pass

    prompt = (
        f"Company: {company}\nRole: {role_title}\n"
        "CandidateKB:\n"
        + json.dumps(candidate_kb.model_dump(), ensure_ascii=False)
        + "\nVisible numbered elements:\n"
        + json.dumps(catalog, ensure_ascii=False)
    )

    plan = llm.generate_multimodal_json(
        system_instruction=VISION_SOM_SYSTEM_PROMPT,
        prompt=prompt,
        image_bytes=screenshot_bytes,
        mime_type="image/jpeg",
        response_schema=VisionActionPlan,
    )
    assert isinstance(plan, VisionActionPlan)

    if plan.is_human_blocker or plan.is_confirmation_page:
        return plan, 0

    executed = 0
    actions_to_run = list(plan.actions)
    if plan.is_final_submit and dry_run and actions_to_run:
        # In dry-run mode, perform fills/uploads but do NOT click the final submit button
        if actions_to_run[-1].action == "click":
            actions_to_run = actions_to_run[:-1]

    for act in actions_to_run:
        if act.action == "skip":
            continue
        loc = page.locator(f"[data-jh-som='{act.mark_id}']").first
        if await loc.count() == 0:
            continue
        try:
            if act.action == "upload_cv":
                ok = await upload_file_universal(page.main_frame, page, loc, cv_pdf_path)
                if ok:
                    executed += 1
            elif act.action == "fill":
                await loc.scroll_into_view_if_needed(timeout=2000)
                await loc.fill(act.value, timeout=2500)
                executed += 1
            elif act.action == "click":
                await loc.scroll_into_view_if_needed(timeout=2000)
                await loc.click(timeout=2500)
                executed += 1
                await asyncio.sleep(0.35)
        except Exception as exc:
            logger.debug("Vision SoM action on mark %d failed: %s", act.mark_id, exc)

    return plan, executed
