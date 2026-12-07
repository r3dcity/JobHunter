"""Layer 0: Cookie consent banner dismissal & Job-Description-to-Application-Form navigator."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from playwright.async_api import Page

logger = logging.getLogger(__name__)

COOKIE_ACCEPT_SELECTORS = (
    "#onetrust-accept-btn-handler",
    "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll",
    "#CybotCookiebotDialogBodyButtonAccept",
    "button[id*='accept-cookie' i]",
    "button[data-testid*='cookie-accept' i]",
    "button[data-cookiefirst-action='accept']",
    ".didomi-components-button--highlight",
    "button.qc-cmp2-summary-buttons__accept",
)

DISMISS_COOKIE_TEXT_JS = """
() => {
  const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();
  const ACCEPT_RE = /^(accept all|accept cookies|acceptă toate|accepta toate|acceptă cookie|de acord|allow all|i agree|got it|ok, accept)$/i;
  const CONTAINER_RE = /(cookie|consent|gdpr|privacy|onetrust|cookiebot|didomi|cmp)/i;

  for (const btn of document.querySelectorAll('button, a[role="button"]')) {
    const r = btn.getBoundingClientRect();
    if (r.width < 20 || r.height < 16) continue;
    const txt = clean(btn.innerText || btn.textContent || btn.getAttribute('aria-label'));
    if (!ACCEPT_RE.test(txt)) continue;
    const parent = btn.closest('[id], [class], [role="dialog"], [role="alertdialog"]');
    const ctx = parent ? `${parent.id || ''} ${parent.className || ''} ${parent.textContent?.slice(0, 200) || ''}` : '';
    if (CONTAINER_RE.test(ctx) || ACCEPT_RE.test(txt)) {
      try {
        btn.click();
        return txt;
      } catch {}
    }
  }
  return '';
}
"""

FIND_LANDING_APPLY_CTA_JS = """
() => {
  const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();
  const APPLY_CTA_RE = /^(apply|apply now|apply for this job|apply for this role|apply for this position|apply to this job|i'm interested|start application|aplică|aplica|aplică acum|aplica acum|trimite cv|apply via company site|apply on company site)$/i;
  const APPLY_PARTIAL_RE = /(apply for this (job|role|position)|apply now|aplic[aă] acum|i'm interested)/i;

  // Count visible form fields in main document first (excluding search bars)
  const inputs = Array.from(
    document.querySelectorAll('input:not([type="hidden"]):not([type="search"]):not([type="submit"]):not([type="button"]), textarea, select')
  ).filter((el) => {
    if (el.closest('header, nav, [role="search"], [class*="search"]')) return false;
    const r = el.getBoundingClientRect();
    return (r.width > 0 && r.height > 0) || el.type === 'file';
  });

  if (inputs.length >= 2) {
    return { already_has_form: true, found: false, text: '', href: '' };
  }

  // Known ATS apply-tab selectors first
  const prioritySelectors = [
    'button[data-ui="overview-apply-now"]',
    'a[data-qa="btn-apply-bottom"]',
    'a.postings-btn[href*="/apply"]',
    'a[href*="/application"]',
    'button[id*="apply" i]',
    'a[id*="apply" i]',
  ];
  for (const sel of prioritySelectors) {
    const el = document.querySelector(sel);
    if (!el) continue;
    const r = el.getBoundingClientRect();
    if (r.width >= 30 && r.height >= 20) {
      el.setAttribute('data-jh-apply-cta', '1');
      return {
        already_has_form: false,
        found: true,
        text: clean(el.innerText || el.textContent),
        href: el.getAttribute('href') || '',
      };
    }
  }

  // Generic CTA scan
  const candidates = Array.from(document.querySelectorAll('a, button, [role="button"]'));
  for (const el of candidates) {
    if (el.closest('header, nav, footer')) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 30 || r.height < 20) continue;
    const txt = clean(el.innerText || el.textContent || el.getAttribute('aria-label'));
    if (!txt || txt.length > 50) continue;
    if (APPLY_CTA_RE.test(txt) || APPLY_PARTIAL_RE.test(txt)) {
      el.setAttribute('data-jh-apply-cta', '1');
      return {
        already_has_form: false,
        found: true,
        text: txt,
        href: el.getAttribute('href') || '',
      };
    }
  }

  return { already_has_form: false, found: false, text: '', href: '' };
}
"""


async def dismiss_overlays_and_cookies(page: Page) -> bool:
    """Safely dismiss cookie/GDPR banners that obstruct form controls."""
    for sel in COOKIE_ACCEPT_SELECTORS:
        try:
            loc = page.locator(sel).first
            if await loc.count() > 0 and await loc.is_visible():
                await loc.click(timeout=1500)
                await asyncio.sleep(0.3)
                logger.debug("Dismissed cookie banner via %s", sel)
                return True
        except Exception:
            continue

    try:
        clicked_txt: str = await page.evaluate(DISMISS_COOKIE_TEXT_JS)
        if clicked_txt:
            await asyncio.sleep(0.3)
            logger.debug("Dismissed cookie banner via text '%s'", clicked_txt)
            return True
    except Exception:
        pass
    return False


async def _has_embedded_form_in_any_frame(page: Page) -> bool:
    """Return True if any iframe already contains >= 2 visible form controls."""
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        try:
            cnt = await frame.evaluate(
                """() => {
                  return Array.from(document.querySelectorAll('input:not([type="hidden"]):not([type="submit"]), textarea, select'))
                    .filter((el) => {
                      const r = el.getBoundingClientRect();
                      return (r.width > 0 && r.height > 0) || el.type === 'file';
                    }).length;
                }"""
            )
            if cnt >= 2:
                return True
        except Exception:
            continue
    return False


async def navigate_to_application_form(page: Page, *, max_hops: int = 2) -> Page:
    """Navigate from a Job Description landing page to the actual application form.

    Handles cookie banners, same-tab navigation, '#application' tabs, embedded iframes,
    and newly spawned external ATS tabs. Returns the active Playwright Page containing the form.
    """
    active_page = page
    for hop in range(max_hops):
        await dismiss_overlays_and_cookies(active_page)
        if await _has_embedded_form_in_any_frame(active_page):
            return active_page

        try:
            probe: dict[str, Any] = await active_page.evaluate(FIND_LANDING_APPLY_CTA_JS)
        except Exception:
            return active_page

        if probe.get("already_has_form") or not probe.get("found"):
            return active_page

        cta_loc = active_page.locator("[data-jh-apply-cta='1']").first
        if await cta_loc.count() == 0:
            return active_page

        logger.info(
            "Layer 0 Navigator (hop %d): clicking landing CTA '%s' on %s",
            hop + 1,
            probe.get("text", ""),
            active_page.url,
        )

        # Click CTA and detect whether it spawns a new tab or navigates in-place
        new_page: Page | None = None
        try:
            async with active_page.context.expect_page(timeout=3500) as new_tab_info:
                await cta_loc.scroll_into_view_if_needed(timeout=2000)
                await cta_loc.click(timeout=2500)
            new_page = await new_tab_info.value
        except Exception:
            new_page = None

        if new_page is not None:
            try:
                await new_page.wait_for_load_state("domcontentloaded", timeout=15000)
            except Exception:
                pass
            await asyncio.sleep(0.8)
            active_page = new_page
        else:
            try:
                await active_page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
            await asyncio.sleep(0.8)

    return active_page
