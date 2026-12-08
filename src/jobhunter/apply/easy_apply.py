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
    const seen = new Set();
    const visit = (node) => {
      if (!node || !node.querySelectorAll) return;
      for (const el of node.querySelectorAll(selector)) {
        if (!seen.has(el)) {
          seen.add(el);
          out.push(el);
        }
      }
      for (const el of node.querySelectorAll('*')) {
        if (el.shadowRoot) visit(el.shadowRoot);
      }
    };
    visit(root);
    return out;
  };

  // Clear stale tags from prior jobs
  for (const prev of queryAllDeep(document, '[data-jh-easy-btn="1"]')) {
    prev.removeAttribute('data-jh-easy-btn');
  }

  for (const fb of queryAllDeep(document, '.artdeco-inline-feedback__message')) {
    if (ALREADY_RE.test(clean(fb.textContent))) {
      return { kind: 'already_applied', href: '', x: 0, y: 0, clicked: false, outer_html: '' };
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

  const isFilterOrRailCard = (el) =>
    el.getAttribute('role') === 'radio' ||
    (typeof el.className === 'string' && el.className.includes('artdeco-pill')) ||
    Boolean(
      el.closest &&
      el.closest(
        '[role="radiogroup"], [class*="search-reusables__filter"], header, nav, ' +
        '[data-component-type="LazyColumn"], .jobs-search-results-list'
      )
    );

  const prepAndCoords = (el, doClick, forceBlankTarget) => {
    el.scrollIntoView({ block: 'center', inline: 'center' });
    el.setAttribute('data-jh-easy-btn', '1');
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
    return {
      x,
      y,
      clicked,
      href: el.getAttribute('href') || '',
      outer_html: String(el.outerHTML || '').slice(0, 220),
    };
  };

  // 1. Direct SDUI & known Easy Apply selectors
  const sduiCandidates = queryAllDeep(
    document,
    [
      'a[href*="openSDUIApplyFlow=true"]',
      '[aria-label^="LinkedIn Apply" i]',
      '#jobs-apply-button-id',
      '[data-live-test-job-apply-button]',
      'button.jobs-apply-button--top-card',
    ].join(', ')
  ).filter((el) => isVisible(el) && !isFilterOrRailCard(el));

  for (const el of sduiCandidates) {
    const label = `${clean(el.getAttribute('aria-label'))} ${clean(el.innerText || el.textContent)}`.trim();
    const href = el.getAttribute('href') || '';
    const hasLinkedInIcon = Boolean(el.querySelector && el.querySelector('svg[data-test-icon*="linkedin"]'));
    if (EASY_RE.test(label) || /openSDUIApplyFlow=true/i.test(href) || hasLinkedInIcon) {
      const info = prepAndCoords(el, Boolean(clickEasyNow), false);
      return { kind: 'easy', ...info };
    }
  }

  // 2. Main detail pane buttons/links (Easy Apply vs External Apply)
  const candidates = queryAllDeep(
    document,
    'button.jobs-apply-button, a.jobs-apply-button, main button, main a, [class*="jobs-details"] button, [class*="jobs-details"] a'
  ).filter((el) => isVisible(el) && !isFilterOrRailCard(el));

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

  return { kind: 'none', href: '', x: 0, y: 0, clicked: false, outer_html: '' };
}
"""

WAIT_EASY_MODAL_JS = """
() => {
  const queryAllDeep = (root, selector) => {
    const out = [];
    const seen = new Set();
    const visit = (node) => {
      if (!node || !node.querySelectorAll) return;
      for (const el of node.querySelectorAll(selector)) {
        if (!seen.has(el)) {
          seen.add(el);
          out.push(el);
        }
      }
      for (const el of node.querySelectorAll('*')) {
        if (el.shadowRoot) visit(el.shadowRoot);
      }
    };
    visit(root);
    return out;
  };

  const dialogSel = [
    '.artdeco-modal.jobs-easy-apply-modal',
    '[class*="jobs-easy-apply-modal"]',
    '[data-sdui-component*="apply" i]',
    '[role="dialog"]',
    '[role="alertdialog"]',
    '.artdeco-modal',
  ].join(', ');

  for (const d of queryAllDeep(document, dialogSel)) {
    const r = d.getBoundingClientRect();
    if (r.width < 200 || r.height < 140) continue;
    const cs = window.getComputedStyle(d);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') < 0.05) {
      continue;
    }
    const controls = queryAllDeep(
      d,
      'input:not([type="hidden"]), textarea, select, button, [role="combobox"]'
    );
    if (controls.length > 0) return true;
  }

  // Full-page SDUI apply flow (no modal wrapper)
  const href = String(window.location.href || '');
  if (/(\\/apply\\/|openSDUIApplyFlow=true)/i.test(href)) {
    const mainEl = document.querySelector('main') || document.body;
    if (mainEl) {
      const inputs = queryAllDeep(
        mainEl,
        'input:not([type="hidden"]):not([type="search"]), textarea, select, [role="combobox"]'
      );
      if (inputs.length > 0) return true;
    }
  }
  return false;
}
"""

DIAGNOSE_EASY_MODAL_JS = """
() => {
  const shadowHosts = Array.from(document.querySelectorAll('[data-testid="interop-shadowdom"]'));
  const dialogs = [];
  const visit = (node, depth) => {
    if (!node || !node.querySelectorAll || depth > 4) return;
    for (const d of node.querySelectorAll('[role="dialog"], [role="alertdialog"], .artdeco-modal')) {
      const r = d.getBoundingClientRect();
      dialogs.push({
        tag: d.tagName.toLowerCase(),
        role: d.getAttribute('role') || '',
        w: Math.round(r.width),
        h: Math.round(r.height),
        text: String(d.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 120),
      });
    }
    for (const el of node.querySelectorAll('*')) {
      if (el.shadowRoot) visit(el.shadowRoot, depth + 1);
    }
  };
  visit(document, 0);
  return {
    url: window.location.href,
    shadow_host_count: shadowHosts.length,
    dialogs: dialogs.slice(0, 6),
  };
}
"""

CLEANUP_MODALS_JS = """
() => {
  const DISCARD_RE = /(discard|renun[tț]|anulare|nu salva)/i;
  const CLOSE_RE = /(dismiss|close|done|[îi]nchide|terminat)/i;

  const clickMatching = (root) => {
    if (!root || !root.querySelectorAll) return false;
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

  for (const shadowHost of document.querySelectorAll('[data-testid="interop-shadowdom"]')) {
    if (shadowHost && shadowHost.shadowRoot && clickMatching(shadowHost.shadowRoot)) {
      return true;
    }
  }
  const modal = document.querySelector('.artdeco-modal, [role="dialog"], [role="alertdialog"]');
  if (modal) return clickMatching(modal);
  return false;
}
"""


async def _cleanup_linkedin_modals(page: Page) -> None:
    for _ in range(4):
        try:
            clicked = await page.evaluate(CLEANUP_MODALS_JS)
        except Exception:
            break
        if not clicked:
            break
        await asyncio.sleep(0.5)


async def _is_easy_modal_ready(page: Page) -> bool:
    """Return True if an Easy Apply modal or full-page SDUI form is ready in main frame or any iframe."""
    try:
        if await page.evaluate(WAIT_EASY_MODAL_JS):
            return True
    except Exception:
        pass
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        url_l = (frame.url or "").lower()
        if any(skip in url_l for skip in ("recaptcha", "hcaptcha", "turnstile", "doubleclick")):
            continue
        try:
            if await frame.evaluate(WAIT_EASY_MODAL_JS):
                return True
        except Exception:
            continue
    return False


async def _is_job_already_open_on_page(page: Page, linkedin_job_id: str) -> bool:
    if not linkedin_job_id:
        return False
    cur_url = page.url
    if f"currentJobId={linkedin_job_id}" in cur_url or f"/jobs/view/{linkedin_job_id}" in cur_url:
        return True
    try:
        # Check detail pane only (explicitly exclude left-rail LazyColumn job cards)
        return bool(
            await page.evaluate(
                """(jobId) => {
                  const links = document.querySelectorAll(`main a[href*="/jobs/view/${jobId}"]`);
                  for (const a of links) {
                    if (!a.closest('[data-component-type="LazyColumn"], .jobs-search-results-list')) {
                      return true;
                    }
                  }
                  return false;
                }""",
                linkedin_job_id,
            )
        )
    except Exception:
        return False


async def _wait_for_easy_modal_with_retry(page: Page, max_attempts: int = 24) -> bool:
    """Wait up to ~9.6s for LinkedIn Easy Apply modal, retrying once with trusted mouse click."""
    for attempt in range(max_attempts):
        if await _is_easy_modal_ready(page):
            return True
        # At ~3.6s, retry once with a fresh trusted mouse click on the apply button
        if attempt == 9:
            try:
                fresh = await page.evaluate(ACT_ON_APPLY_CONTROL_JS, False)
                if fresh.get("kind") == "easy" and fresh.get("x") and fresh.get("y"):
                    await page.mouse.click(float(fresh["x"]), float(fresh["y"]))
            except Exception:
                pass
        await asyncio.sleep(0.4)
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
    and falls back to direct SDUI apply URL (`?openSDUIApplyFlow=true`) if modal click fails.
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

    # Locate and tag the apply control without firing an untrusted JS click first
    ctrl: dict[str, Any] = {
        "kind": "none",
        "href": "",
        "x": 0,
        "y": 0,
        "clicked": False,
        "outer_html": "",
    }
    for _ in range(14):
        ctrl = await page.evaluate(ACT_ON_APPLY_CONTROL_JS, False)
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
                blocker_code="already_applied",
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
                blocker_code="missing_cta",
                blocker_reason="Apply button not found on LinkedIn job page (job may be closed or already applied).",
            ),
            "",
        )

    if kind == "easy":
        # Tier 1: Trusted Playwright locator click (sets isTrusted=true and pierces open shadow DOM)
        clicked_trusted = False
        try:
            easy_loc = page.locator("[data-jh-easy-btn='1']").first
            if await easy_loc.count() > 0:
                await easy_loc.click(timeout=3000)
                clicked_trusted = True
        except Exception:
            clicked_trusted = False

        if not clicked_trusted:
            if ctrl.get("x") and ctrl.get("y"):
                await page.mouse.click(float(ctrl["x"]), float(ctrl["y"]))
            else:
                await page.evaluate(ACT_ON_APPLY_CONTROL_JS, True)

        modal_ready = await _wait_for_easy_modal_with_retry(page)

        # Tier 3: Direct SDUI Apply URL fallback in a dedicated tab
        if not modal_ready:
            raw_href = str(ctrl.get("href") or "").strip()
            direct_sdui_url = ""
            if raw_href and "openSDUIApplyFlow" in raw_href:
                direct_sdui_url = urljoin(page.url, raw_href)
            elif job_url and "/jobs/view/" in job_url:
                sep = "&" if "?" in job_url else "?"
                direct_sdui_url = f"{job_url}{sep}openSDUIApplyFlow=true"

            if direct_sdui_url:
                logger.info(
                    "Easy Apply click did not open modal for %s; trying direct SDUI URL fallback (%s)",
                    company,
                    direct_sdui_url,
                )
                sdui_tab = await page.context.new_page()
                try:
                    await sdui_tab.goto(direct_sdui_url, wait_until="domcontentloaded", timeout=25000)
                    await asyncio.sleep(1.2)
                    if await _wait_for_easy_modal_with_retry(sdui_tab, max_attempts=16):
                        try:
                            outcome = await adaptive_agent.apply(
                                page=sdui_tab,
                                company=company,
                                role_title=role_title,
                                cv_pdf_path=cv_pdf_path,
                                cv_summary_text=cv_summary_text,
                                dry_run=dry_run,
                                platform_name="LinkedIn Easy Apply",
                            )
                            return outcome, ""
                        finally:
                            await _cleanup_linkedin_modals(sdui_tab)
                except Exception as exc:
                    logger.debug("Direct SDUI fallback failed for %s: %s", company, exc)
                finally:
                    try:
                        await sdui_tab.close()
                    except Exception:
                        pass

            # Save diagnostic screenshot + DOM telemetry so future LinkedIn changes are immediately visible
            shot_path = ""
            try:
                diag = await page.evaluate(DIAGNOSE_EASY_MODAL_JS)
                logger.warning(
                    "Easy Apply modal did not open for %s (%s). diag=%s button=%s",
                    company,
                    role_title,
                    diag,
                    ctrl.get("outer_html", ""),
                )
                safe_id = linkedin_job_id or "unknown"
                shot = adaptive_agent.screenshot_dir / f"easy_apply_fail_{safe_id}.png"
                adaptive_agent.screenshot_dir.mkdir(parents=True, exist_ok=True)
                await page.screenshot(path=str(shot), full_page=False)
                shot_path = str(shot)
            except Exception:
                pass

            return (
                ApplyOutcome(
                    success=False,
                    dry_run=dry_run,
                    platform="LinkedIn Easy Apply",
                    blocker_code="modal_not_opened",
                    blocker_reason="Clicked Easy Apply, but the application modal did not open.",
                    screenshot_path=shot_path,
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
