"""Layer 2: Custom React/ARIA widget, portal dropdown, file-chooser, and contenteditable primitives."""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from playwright.async_api import Frame, Locator, Page

logger = logging.getLogger(__name__)

PORTAL_OPTION_SELECTORS = (
    "[role='listbox'] [role='option']",
    "[role='menu'] [role='menuitem']",
    "[class*='select__option']",
    ".MuiMenuItem-root",
    ".ant-select-item-option",
    ".basic-typeahead__selectable",
    ".search-typeahead-v2__hit",
    "ul[role='listbox'] li",
)

_YES_SYNONYMS = {"yes", "da", "true", "ja", "oui"}
_NO_SYNONYMS = {"no", "nu", "false", "nein", "non"}


_KNOWN_COUNTRY_CODES = (
    "+1",
    "+40", "+44", "+49", "+33", "+34", "+39", "+31", "+48", "+36", "+43", "+41", "+45", "+46", "+47",
    "+32", "+30", "+351", "+352", "+353", "+358", "+359", "+370", "+371", "+372", "+380", "+385",
    "+386", "+420", "+421", "+91", "+61", "+65", "+81", "+971", "+972",
)


def split_phone_number(phone: str) -> tuple[str, str]:
    """Split an international phone number like '+40728922213' into ('+40', '728922213')."""
    cleaned = re.sub(r"[\s\-()]+", "", (phone or "").strip())
    for cc in sorted(_KNOWN_COUNTRY_CODES, key=len, reverse=True):
        if cleaned.startswith(cc) and len(cleaned) - len(cc) >= 6:
            return cc, cleaned[len(cc):]
    match = re.match(r"^(\+\d{1,3}?)(\d{7,12})$", cleaned)
    if match:
        return match.group(1), match.group(2)
    return "", cleaned


def _option_matches(candidate: str, desired: str) -> bool:
    cand_l = candidate.strip().lower()
    des_l = desired.strip().lower()
    if not cand_l or not des_l:
        return False
    if cand_l == des_l or des_l in cand_l or cand_l in des_l:
        return True
    if des_l in _YES_SYNONYMS and cand_l in _YES_SYNONYMS:
        return True
    if des_l in _NO_SYNONYMS and cand_l in _NO_SYNONYMS:
        return True
    return False


async def fill_custom_dropdown(
    frame: Frame,
    page: Page,
    locator: Locator,
    desired_value: str,
) -> bool:
    """Interact with custom non-native ARIA / React-Select / MUI / AntD dropdowns."""
    try:
        await locator.scroll_into_view_if_needed(timeout=2000)
        await locator.click(timeout=2500)
        await asyncio.sleep(0.35)
    except Exception as exc:
        logger.debug("Custom dropdown click failed: %s", exc)
        return False

    # If clicking opened/focused an inner search input, type to filter options
    try:
        inner_input = locator.locator("input").first
        if await inner_input.count() > 0 and await inner_input.is_visible():
            await inner_input.fill(desired_value, timeout=1500)
            await asyncio.sleep(0.35)
    except Exception:
        pass

    # Search for rendered dropdown options in both owning frame and top-level document body portals
    search_roots: list[Frame | Page] = [frame]
    if frame != page.main_frame:
        search_roots.append(page)

    for root in search_roots:
        for sel in PORTAL_OPTION_SELECTORS:
            opts = root.locator(sel)
            count = await opts.count()
            if count == 0:
                continue
            for idx in range(min(count, 40)):
                opt = opts.nth(idx)
                try:
                    if not await opt.is_visible():
                        continue
                    txt = (await opt.inner_text()).strip()
                    if _option_matches(txt, desired_value):
                        await opt.click(timeout=2000)
                        await asyncio.sleep(0.2)
                        return True
                except Exception:
                    continue

    # Fallback: press Enter if typing narrowed down to a single option
    try:
        await page.keyboard.press("Enter")
        await asyncio.sleep(0.2)
        return True
    except Exception:
        return False


async def upload_file_universal(
    frame: Frame,
    page: Page,
    locator: Locator,
    file_path: Path,
) -> bool:
    """Upload a CV via native input[type='file'] OR JS-triggered dropzone file chooser."""
    # 1. Direct native file input
    try:
        tag = await locator.evaluate("el => el.tagName.toLowerCase()")
        inp_type = await locator.evaluate("el => (el.getAttribute('type') || '').toLowerCase()")
        if tag == "input" and inp_type == "file":
            await locator.set_input_files(str(file_path), timeout=3000)
            return True
    except Exception:
        pass

    # 2. Hidden input[type='file'] inside the same container/form
    try:
        hidden_input = frame.locator("input[type='file']").first
        if await hidden_input.count() > 0:
            await hidden_input.set_input_files(str(file_path), timeout=3000)
            return True
    except Exception:
        pass

    # 3. Click dropzone/button while intercepting Playwright's native file chooser dialog
    try:
        async with page.expect_file_chooser(timeout=4000) as fc_info:
            await locator.scroll_into_view_if_needed(timeout=2000)
            await locator.click(timeout=2500)
        chooser = await fc_info.value
        await chooser.set_files(str(file_path))
        await asyncio.sleep(0.4)
        return True
    except Exception as exc:
        logger.debug("Universal file chooser upload failed: %s", exc)
        return False


async def fill_contenteditable(locator: Locator, text: str) -> bool:
    """Fill rich-text / contenteditable elements reliably."""
    try:
        await locator.scroll_into_view_if_needed(timeout=2000)
        await locator.click(timeout=2000)
        await locator.fill(text, timeout=2500)
        return True
    except Exception:
        try:
            await locator.evaluate(
                """(el, val) => {
                  el.focus();
                  el.innerText = val;
                  el.dispatchEvent(new Event('input', { bubbles: true }));
                  el.dispatchEvent(new Event('change', { bubbles: true }));
                }""",
                text,
            )
            return True
        except Exception:
            return False


async def wait_for_dom_settled(frame: Frame, *, wait_ms: int = 350) -> None:
    """Brief settle delay so conditional fields revealed by radio/select clicks mount cleanly."""
    await asyncio.sleep(wait_ms / 1000.0)
    try:
        await frame.evaluate(
            "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
        )
    except Exception:
        pass
