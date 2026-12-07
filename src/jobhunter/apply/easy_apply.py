"""LinkedIn Easy Apply (SDUI Shadow DOM + Classic + Multilingual) and External ATS tab handoff."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from playwright.async_api import Page

from jobhunter.apply.adaptive_agent import AdaptiveDOMFormAgent, ApplyOutcome
from jobhunter.apply.ats_router import ExternalATSRouter
from jobhunter.apply.rate_limiter import RateLimiter

logger = logging.getLogger(__name__)

ACT_ON_APPLY_CONTROL_JS = """
(clickEasyNow) => {
  const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();
  const EASY_RE = /(easy apply|aplicare simpl[aă]|candidatur[aă] simpl[aă]|linkedin apply|einfach bewerben|candidature simplifi)/i;
  const EXT_RE = /^(apply|apply now|apply on company website|aplica[tț]i|aplic[aă]|aplic[aă] acum|aplica[tț]i pe site-ul companiei)$/i;
  const ALREADY_RE = /(application submitted|applied\\s+\\d|candidatur[aă]\\s+trimis[aă]|a[tț]i\\s+aplicat)/i;

  const queryAllDeep = (root, selector) => {
    const out = [];
    const visit = (node) => {
      if (!node) return;
      if (node.querySelectorAll) {
        out.push(...node.querySelectorAll(selector));
        for (const el of node.querySelectorAll('*')) {
          if (el.shadowRoot) visit(el.shadowRoot);
        }
      }
    };
    visit(root);
    return out;
  };

  for (const fb of queryAllDeep(document, '.artdeco-inline-feedback__message')) {
    if (ALREADY_RE.test(clean(fb.textContent))) {
      return { kind: 'already_applied', href: '', x: 0, y: 0, clicked: false };
    }
  }

  const isVisible = (el) => {
    if (!el || !el.isConnected) return false;
    const cs = window.getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') < 0.05) {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width >= 20 && r.height >= 16;
  };

  const isFilterPill = (el) =>
    el.getAttribute('role') === 'radio' ||
    (typeof el.className === 'string' && el.className.includes('artdeco-pill')) ||
    Boolean(el.closest && el.closest('[role="radiogroup"], [class*="search-reusables__filter"], header, nav'));

  const prepAndCoords = (el, doClick, forceBlankTarget) => {
    el.scrollIntoView({ block: 'center', inline: 'center' });
    if (forceBlankTarget && el.tagName === 'A' && el.getAttribute('href')) {
      el.setAttribute('target', '_blank');
    }
    const r = el.getBoundingClientRect();
    const x = Math.round(r.left + r.width / 2);
    const y = Math.round(r.top + r.height / 2);
    let clicked = false;
    if (doClick) {
      try {
        el.click();
        clicked = true;
      } catch {}
    }
    return { x, y, clicked, href: el.getAttribute('href') || '' };
  };

  // 1. Direct SDUI Easy Apply link (`openSDUIApplyFlow=true` or `LinkedIn Apply...`)
  const sduiCandidates = queryAllDeep(
    document,
    'a[href*="openSDUIApplyFlow=true"], [aria-label^="LinkedIn Apply" i]'
  ).filter((el) => isVisible(el) && !isFilterPill(el));

  if (sduiCandidates.length > 0) {
    const info = prepAndCoords(sduiCandidates[0], Boolean(clickEasyNow), false);
    return { kind: 'easy', ...info };
  }

  // 2. Main detail pane buttons/links (Easy Apply vs External Apply)
  const candidates = queryAllDeep(
    document,
    'button.jobs-apply-button, a.jobs-apply-button, main button, main a, [class*="jobs-details"] button, [class*="jobs-details"] a'
  ).filter((el) => isVisible(el) && !isFilterPill(el));

  for (const el of candidates) {
    const label = `${clean(el.getAttribute('aria-label'))} ${clean(el.innerText || el.textContent)}`.trim();
    if (EASY_RE.test(label)) {
      const info = prepAndCoords(el, Boolean(clickEasyNow), false);
      return { kind: 'easy', ...info };
    }
  }

  for (const el of candidates) {
    const aria = clean(el.getAttribute('aria-label'));
    const txt = clean(el.innerText || el.textContent);
    const href = el.getAttribute('href') || '';
    const cls = typeof el.className === 'string' ? el.className : '';
    if (
      cls.includes('jobs-apply-button') ||
      EXT_RE.test(txt) ||
      EXT_RE.test(aria) ||
      /company website|site-ul companiei|externalApply/i.test(`${aria} ${href}`)
    ) {
      const info = prepAndCoords(el, false, true);
      return { kind: 'external', ...info };
    }
  }

  return { kind: 'none', href: '', x: 0, y: 0, clicked: false };
}
"""

WAIT_EASY_MODAL_JS = """
() => {
  const shadowHost = document.querySelector('[data-testid="interop-shadowdom"]');
  if (shadowHost && shadowHost.shadowRoot) {
    const d = shadowHost.shadowRoot.querySelector('[role="dialog"], [role="alertdialog"]');
    if (d && d.getBoundingClientRect().height >= 100) return true;
  }
  const classic = document.querySelector(
    '.artdeco-modal.jobs-easy-apply-modal, [class*="jobs-easy-apply-modal"], .artdeco-modal[role="dialog"]'
  );
  return Boolean(classic && classic.getBoundingClientRect().height >= 100);
}
"""

CLEANUP_MODALS_JS = """
() => {
  const DISCARD_RE = /(discard|renun[tț]|anulare|nu salva)/i;
  const CLOSE_RE = /(dismiss|close|done|[îi]nchide|terminat)/i;

  const clickMatching = (root) => {
    if (!root) return false;
    const secBtn = root.querySelector('button[data-test-dialog-secondary-btn]');
    if (secBtn && DISCARD_RE.test(secBtn.textContent || '')) {
      secBtn.click();
      return true;
    }
    for (const btn of root.querySelectorAll('button')) {
      const lbl = `${btn.getAttribute('aria-label') || ''} ${btn.textContent || ''}`;
      if (DISCARD_RE.test(lbl)) {
        btn.click();
        return true;
      }
    }
    const dismiss =
      root.querySelector('.artdeco-modal__dismiss') ||
      Array.from(root.querySelectorAll('button')).find((b) =>
        CLOSE_RE.test(`${b.getAttribute('aria-label') || ''} ${b.textContent || ''}`)
      );
    if (dismiss) {
      dismiss.click();
      return true;
    }
    return false;
  };

  const shadowHost = document.querySelector('[data-testid="interop-shadowdom"]');
  if (shadowHost && shadowHost.shadowRoot) {
    if (clickMatching(shadowHost.shadowRoot)) return true;
  }
  const modal = document.querySelector('.artdeco-modal, [role="dialog"], [role="alertdialog"]');
  if (modal) return clickMatching(modal);
  return false;
}
"""


async def _cleanup_linkedin_modals(page: Page) -> None:
    for _ in range(4):
        clicked = await page.evaluate(CLEANUP_MODALS_JS)
        if not clicked:
            break
        await asyncio.sleep(0.5)


async def _is_job_already_open_on_page(page: Page, linkedin_job_id: str) -> bool:
    if not linkedin_job_id:
        return False
    cur_url = page.url
    if f"currentJobId={linkedin_job_id}" in cur_url or f"/jobs/view/{linkedin_job_id}" in cur_url:
        return True
    try:
        cnt = await page.locator(f"main a[href*='/jobs/view/{linkedin_job_id}']").count()
        return cnt > 0
    except Exception:
        return False


async def apply_to_linkedin_job(
    *,
    page: Page,
    job_url: str,
    company: str,
    role_title: str,
    cv_pdf_path: Path,
    cv_summary_text: str,
    adaptive_agent: AdaptiveDOMFormAgent,
    ats_router: ExternalATSRouter,
    rate_limiter: RateLimiter,
    dry_run: bool = True,
    linkedin_job_id: str = "",
) -> tuple[ApplyOutcome, str]:
    """Apply via Easy Apply modal or newly opened external ATS tab.

    Reuses the already-hydrated search detail pane when `linkedin_job_id` is currently active,
    avoiding a redundant 15-second page reload and React SSR re-hydration race.
    """
    already_open = await _is_job_already_open_on_page(page, linkedin_job_id)
    if not already_open:
        if linkedin_job_id:
            # Open in a separate tab so the search-results page keeps its scroll & card state
            detail_tab = await page.context.new_page()
            try:
                return await apply_to_linkedin_job(
                    page=detail_tab,
                    job_url=job_url,
                    company=company,
                    role_title=role_title,
                    cv_pdf_path=cv_pdf_path,
                    cv_summary_text=cv_summary_text,
                    adaptive_agent=adaptive_agent,
                    ats_router=ats_router,
                    rate_limiter=rate_limiter,
                    dry_run=dry_run,
                    linkedin_job_id="",
                )
            finally:
                await detail_tab.close()
        await page.goto(job_url, wait_until="domcontentloaded", timeout=25000)
        await asyncio.sleep(0.8)

    # Atomically locate (and if Easy Apply, immediately click!) with zero gap for React re-renders
    ctrl: dict[str, Any] = {"kind": "none", "href": "", "x": 0, "y": 0, "clicked": False}
    for _ in range(14):
        ctrl = await page.evaluate(ACT_ON_APPLY_CONTROL_JS, True)
        if ctrl.get("kind") != "none":
            break
        await asyncio.sleep(0.5)

    # If the split-pane on search-results didn't expose an apply button, fall back once to job_url
    if ctrl.get("kind") == "none" and already_open:
        detail_tab = await page.context.new_page()
        try:
            return await apply_to_linkedin_job(
                page=detail_tab,
                job_url=job_url,
                company=company,
                role_title=role_title,
                cv_pdf_path=cv_pdf_path,
                cv_summary_text=cv_summary_text,
                adaptive_agent=adaptive_agent,
                ats_router=ats_router,
                rate_limiter=rate_limiter,
                dry_run=dry_run,
                linkedin_job_id="",
            )
        finally:
            await detail_tab.close()

    kind = ctrl.get("kind", "none")

    if kind == "already_applied":
        return (
            ApplyOutcome(
                success=False,
                dry_run=dry_run,
                platform="LinkedIn",
                blocker_reason="Already applied to this job on LinkedIn.",
            ),
            "",
        )

    if kind == "none":
        return (
            ApplyOutcome(
                success=False,
                dry_run=dry_run,
                platform="LinkedIn",
                blocker_reason="Apply button not found on LinkedIn job page (job may be closed or already applied).",
            ),
            "",
        )

    if kind == "easy":
        modal_ready = False
        for attempt in range(14):
            if await page.evaluate(WAIT_EASY_MODAL_JS):
                modal_ready = True
                break
            # Fallback after 1.5s: dispatch trusted mouse click at fresh button coordinates
            if attempt == 3:
                fresh = await page.evaluate(ACT_ON_APPLY_CONTROL_JS, False)
                if fresh.get("kind") == "easy" and fresh.get("x") and fresh.get("y"):
                    await page.mouse.click(float(fresh["x"]), float(fresh["y"]))
            await asyncio.sleep(0.4)

        if not modal_ready:
            return (
                ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform="LinkedIn Easy Apply",
                    blocker_reason="Clicked Easy Apply, but the application modal did not open.",
                ),
                "",
            )

        await asyncio.sleep(0.4)
        try:
            outcome = await adaptive_agent.apply(
                page=page,
                company=company,
                role_title=role_title,
                cv_pdf_path=cv_pdf_path,
                cv_summary_text=cv_summary_text,
                dry_run=dry_run,
                platform_name="LinkedIn Easy Apply",
            )
            return outcome, ""
        finally:
            await _cleanup_linkedin_modals(page)

    # External Apply: open in a separate tab so `page` (search list) never loses its scroll state
    context = page.context
    raw_href = str(ctrl.get("href") or "").strip()
    resolved_href = urljoin(page.url, raw_href) if raw_href else ""

    ext_page: Page | None = None
    close_ext_page = False
    try:
        try:
            async with context.expect_page(timeout=6000) as new_page_info:
                fresh = await page.evaluate(ACT_ON_APPLY_CONTROL_JS, False)
                if fresh.get("x") and fresh.get("y"):
                    await page.mouse.click(float(fresh["x"]), float(fresh["y"]))
            ext_page = await new_page_info.value
            close_ext_page = True
        except Exception:
            if resolved_href and not resolved_href.lower().startswith("javascript:"):
                ext_page = await context.new_page()
                close_ext_page = True
                await ext_page.goto(resolved_href, wait_until="domcontentloaded", timeout=20000)

        if ext_page is None:
            return (
                ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform="External ATS",
                    blocker_reason="External Apply button clicked, but no external ATS page opened.",
                ),
                resolved_href,
            )

        await ext_page.wait_for_load_state("domcontentloaded", timeout=20000)
        await rate_limiter.step_pause()
        ext_url = ext_page.url

        outcome = await ats_router.apply_external(
            page=ext_page,
            company=company,
            role_title=role_title,
            cv_pdf_path=cv_pdf_path,
            cv_summary_text=cv_summary_text,
            dry_run=dry_run,
        )
        return outcome, ext_url
    except Exception as exc:
        logger.warning("External Apply handling failed for %s: %s", company, exc)
        return (
            ApplyOutcome(
                success=False,
                dry_run=dry_run,
                platform="External ATS",
                blocker_reason=f"Could not open or complete external apply page: {exc}",
            ),
            resolved_href,
        )
    finally:
        if close_ext_page and ext_page is not None:
            try:
                await ext_page.close()
            except Exception:
                pass
