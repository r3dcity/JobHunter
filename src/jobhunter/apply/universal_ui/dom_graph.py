"""Layer 1: Multi-frame (iframe) + Shadow DOM + ARIA custom-widget snapshot extractor."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from playwright.async_api import Frame, Locator, Page

logger = logging.getLogger(__name__)

FRAME_SNAPSHOT_JS = """
({ scopeToModal, framePrefix }) => {
  const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();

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

  const getModalRoot = () => {
    const dialogSelectors = [
      '.artdeco-modal.jobs-easy-apply-modal',
      '[class*="jobs-easy-apply-modal"]',
      '[data-sdui-component*="apply" i]',
      '[role="dialog"]',
      '[role="alertdialog"]',
      '.artdeco-modal',
    ].join(', ');

    const candidates = [];
    // Scan every open shadow root (not just the first interop-shadowdom) + light DOM
    for (const el of queryAllDeep(document, dialogSelectors)) {
      const r = el.getBoundingClientRect();
      if (r.width < 200 || r.height < 140) continue;
      const cs = window.getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') < 0.05) {
        continue;
      }
      const interactiveCount = queryAllDeep(
        el,
        'input:not([type="hidden"]), textarea, select, button, [role="combobox"], [role="radio"], [role="checkbox"]'
      ).length;
      const cls = typeof el.className === 'string' ? el.className.toLowerCase() : '';
      const txt = clean(el.innerText || el.textContent).toLowerCase();
      let score = interactiveCount * 10;
      if (cls.includes('easy-apply') || cls.includes('jobs-easy-apply')) score += 100;
      if (/(apply|aplic|next|înainte|review|verificare|submit|trimite|resume|cv)/i.test(txt)) score += 30;
      if (interactiveCount > 0) {
        candidates.push({ el, score, area: r.width * r.height });
      }
    }

    if (candidates.length > 0) {
      candidates.sort((a, b) => (b.score - a.score) || (b.area - a.area));
      return candidates[0].el;
    }

    // Full-page SDUI Easy Apply route fallback (/jobs/view/.../apply/ or openSDUIApplyFlow=true)
    const href = String(window.location.href || '');
    if (/(\\/apply\\/|openSDUIApplyFlow=true)/i.test(href)) {
      const mainEl = document.querySelector('main') || document.body;
      if (mainEl) {
        const inputs = queryAllDeep(
          mainEl,
          'input:not([type="hidden"]):not([type="search"]), textarea, select, [role="combobox"]'
        );
        if (inputs.length > 0) return mainEl;
      }
    }
    return null;
  };

  let rootContainer = document;
  if (scopeToModal) {
    rootContainer = getModalRoot();
    if (!rootContainer) {
      return { modal_found: false, fields: [], buttons: [], errors: [] };
    }
  }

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

    let groupQuestion = '';
    const fieldset = el.closest('fieldset, [role="radiogroup"], [role="group"]');
    if (fieldset) {
      const legend = fieldset.querySelector('legend, [class*="question"], [class*="label"]');
      if (legend && legend !== labelEl) groupQuestion = clean(legend.innerText || legend.textContent);
    }
    if (!groupQuestion && !optionLabel) {
      const wrapper = el.closest('[class*="form-element"], [class*="form-component"], [class*="field"], [class*="question"], div');
      const nearbyLbl = wrapper ? wrapper.querySelector('label, [class*="label"], h3, h4, p') : null;
      if (nearbyLbl && nearbyLbl !== el) optionLabel = clean(nearbyLbl.innerText || nearbyLbl.textContent);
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
    [
      'input:not([type="hidden"]):not([type="submit"]):not([type="button"])',
      'textarea',
      'select',
      '[role="combobox"]',
      '[role="radio"]',
      '[role="checkbox"]',
      '[role="switch"]',
      '[contenteditable="true"]',
      'button[aria-haspopup="listbox"]',
      '[class*="select__control"]',
      '.MuiSelect-select',
      '.ant-select-selector',
    ].join(', ')
  );

  let fIdx = 0;
  const taggedEls = new Set();

  for (const el of rawControls) {
    if (taggedEls.has(el)) continue;
    if (!scopeToModal && (el.closest('[class*="global-nav"]') || el.closest('[class*="jobs-search-box"]') || el.closest('header nav'))) {
      continue;
    }
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    let type = (el.getAttribute('type') || '').toLowerCase();
    if (!type && (role === 'radio' || role === 'checkbox' || role === 'switch')) type = role;
    if (el.getAttribute('contenteditable') === 'true') type = 'contenteditable';

    const { labelText, labelEl } = findLabelForControl(el);
    const rect = el.getBoundingClientRect();
    const labelRect = labelEl ? labelEl.getBoundingClientRect() : { width: 0, height: 0 };

    const isVisible =
      (rect.width > 0 && rect.height > 0) ||
      type === 'file' ||
      ((type === 'radio' || type === 'checkbox' || type === 'switch') && labelRect.width > 0 && labelRect.height > 0);
    if (!isVisible) continue;

    taggedEls.add(el);
    const fid = `${framePrefix}jh_field_${fIdx++}`;
    el.setAttribute('data-jh-id', fid);
    if (labelEl) labelEl.setAttribute('data-jh-label-id', fid);

    const options = tag === 'select'
      ? Array.from(el.options).map((o) => clean(o.text)).filter(Boolean).slice(0, 40)
      : [];

    const cls = typeof el.className === 'string' ? el.className.toLowerCase() : '';
    const isCustomDropdown = Boolean(
      (tag !== 'select' && tag !== 'input' && (
        role === 'combobox' ||
        el.getAttribute('aria-haspopup') === 'listbox' ||
        cls.includes('select__control') ||
        cls.includes('muiselect') ||
        cls.includes('ant-select')
      ))
    );
    const isAuto = Boolean(
      isCustomDropdown ||
      role === 'combobox' ||
      el.getAttribute('aria-autocomplete') ||
      (el.id || '').toLowerCase().includes('typeahead') ||
      cls.includes('typeahead')
    );

    const isChecked = Boolean(
      el.checked ||
      el.getAttribute('aria-checked') === 'true'
    );

    let currentVal = '';
    if (type === 'checkbox' || type === 'radio' || type === 'switch') {
      currentVal = isChecked ? 'checked' : 'unchecked';
    } else if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      currentVal = String(el.value || '').slice(0, 120);
    } else {
      currentVal = clean(el.innerText || el.textContent).slice(0, 120);
    }

    fields.push({
      field_id: fid,
      tag,
      input_type: type,
      widget_kind: isCustomDropdown ? 'custom_dropdown' : (type === 'contenteditable' ? 'contenteditable' : 'native'),
      label: labelText,
      name: (el.getAttribute('name') || '').slice(0, 100),
      placeholder: (el.getAttribute('placeholder') || '').slice(0, 120),
      required: Boolean(el.required || el.getAttribute('aria-required') === 'true' || labelText.includes('*')),
      is_autocomplete: isAuto,
      checked: isChecked,
      options,
      current_value: currentVal,
    });
  }

  // Detect custom file upload dropzone buttons if no native <input type="file"> was found
  const hasNativeFile = fields.some((f) => f.input_type === 'file');
  if (!hasNativeFile) {
    const UPLOAD_RE = /(upload|attach|choose file|browse|resume|cv|încarcă|incarca|atașează|ataseaza)/i;
    for (const btn of queryAllDeep(rootContainer, 'button, [role="button"], label, [class*="dropzone"], [class*="upload"]')) {
      if (taggedEls.has(btn)) continue;
      const r = btn.getBoundingClientRect();
      if (r.width < 30 || r.height < 20) continue;
      const txt = clean(btn.innerText || btn.textContent || btn.getAttribute('aria-label'));
      if (!txt || txt.length > 80 || !UPLOAD_RE.test(txt)) continue;
      if (!/(resume|cv|file|document|pdf|drop)/i.test(txt)) continue;
      taggedEls.add(btn);
      const fid = `${framePrefix}jh_field_${fIdx++}`;
      btn.setAttribute('data-jh-id', fid);
      fields.push({
        field_id: fid,
        tag: btn.tagName.toLowerCase(),
        input_type: 'file',
        widget_kind: 'file_dropzone',
        label: txt,
        name: '',
        placeholder: '',
        required: true,
        is_autocomplete: false,
        checked: false,
        options: [],
        current_value: '',
      });
      break;
    }
  }

  const IGNORE_BTN_RE = /^(dismiss|close|cancel|discard|save|închide|închideți|renunț|anulare|salvați|back|înapoi)$/i;
  const buttons = [];
  const rawButtons = queryAllDeep(
    rootContainer,
    'button, input[type="submit"], [role="button"]'
  );
  let bIdx = 0;
  for (const btn of rawButtons) {
    if (taggedEls.has(btn)) continue;
    if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
    const rect = btn.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 16) continue;
    const text = clean(btn.innerText || btn.value || btn.textContent);
    const aria = clean(btn.getAttribute('aria-label'));
    if (!text && !aria) continue;
    if (IGNORE_BTN_RE.test(text) || IGNORE_BTN_RE.test(aria)) continue;
    if (typeof btn.className === 'string' && btn.className.includes('artdeco-modal__dismiss')) continue;

    const bid = `${framePrefix}jh_btn_${bIdx++}`;
    btn.setAttribute('data-jh-btn-id', bid);
    buttons.push({
      button_id: bid,
      text: text.slice(0, 80),
      aria_label: aria.slice(0, 120),
    });
  }

  const errors = queryAllDeep(
    rootContainer,
    '.artdeco-inline-feedback--error, [role="alert"], [class*="error-message"], [class*="field-error"], [aria-invalid="true"]'
  )
    .map((e) => clean(e.innerText || e.textContent || e.getAttribute('aria-errormessage')))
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


@dataclass
class MultiFrameSnapshot:
    modal_found: bool = True
    fields: list[dict[str, Any]] = field(default_factory=list)
    buttons: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    frame_by_prefix: dict[str, Frame] = field(default_factory=dict)


async def extract_multiframe_snapshot(
    page: Page, *, scope_to_modal: bool = False
) -> MultiFrameSnapshot:
    """Extract unified fields, buttons, and validation errors across main frame + all embedded iframes."""
    if scope_to_modal:
        raw = await page.main_frame.evaluate(
            FRAME_SNAPSHOT_JS, {"scopeToModal": True, "framePrefix": "f0_"}
        )
        if raw.get("modal_found"):
            return MultiFrameSnapshot(
                modal_found=True,
                fields=raw.get("fields", []),
                buttons=raw.get("buttons", []),
                errors=raw.get("errors", []),
                frame_by_prefix={"f0_": page.main_frame},
            )
        # Fallback: inspect child iframes (LinkedIn SDUI / embedded Easy Apply iframes)
        for idx, frame in enumerate(page.frames):
            if frame == page.main_frame:
                continue
            url_l = (frame.url or "").lower()
            if any(
                skip in url_l
                for skip in ("recaptcha", "hcaptcha", "turnstile", "doubleclick", "googletagmanager")
            ):
                continue
            prefix = f"f{idx}_"
            try:
                f_raw = await frame.evaluate(
                    FRAME_SNAPSHOT_JS, {"scopeToModal": True, "framePrefix": prefix}
                )
                if f_raw.get("modal_found") and (f_raw.get("fields") or f_raw.get("buttons")):
                    return MultiFrameSnapshot(
                        modal_found=True,
                        fields=f_raw.get("fields", []),
                        buttons=f_raw.get("buttons", []),
                        errors=f_raw.get("errors", []),
                        frame_by_prefix={prefix: frame},
                    )
                # If the iframe itself is an apply flow document, scan it unscoped
                if any(k in url_l for k in ("apply", "easyapply", "sdui", "linkedin.com/jobs")):
                    f_full = await frame.evaluate(
                        FRAME_SNAPSHOT_JS, {"scopeToModal": False, "framePrefix": prefix}
                    )
                    if f_full.get("fields") or f_full.get("buttons"):
                        return MultiFrameSnapshot(
                            modal_found=True,
                            fields=f_full.get("fields", []),
                            buttons=f_full.get("buttons", []),
                            errors=f_full.get("errors", []),
                            frame_by_prefix={prefix: frame},
                        )
            except Exception as exc:
                logger.debug("Skipping modal iframe %d (%s): %s", idx, frame.url, exc)
                continue
        return MultiFrameSnapshot(
            modal_found=False,
            fields=[],
            buttons=[],
            errors=[],
            frame_by_prefix={"f0_": page.main_frame},
        )

    combined_fields: list[dict[str, Any]] = []
    combined_buttons: list[dict[str, Any]] = []
    combined_errors: list[str] = []
    frame_by_prefix: dict[str, Frame] = {}

    for idx, frame in enumerate(page.frames):
        prefix = f"f{idx}_"
        frame_by_prefix[prefix] = frame
        try:
            url_l = (frame.url or "").lower()
            if any(
                skip in url_l
                for skip in ("recaptcha", "hcaptcha", "turnstile", "doubleclick", "googletagmanager")
            ):
                continue
            raw = await frame.evaluate(
                FRAME_SNAPSHOT_JS, {"scopeToModal": False, "framePrefix": prefix}
            )
            combined_fields.extend(raw.get("fields", []))
            combined_buttons.extend(raw.get("buttons", []))
            combined_errors.extend(raw.get("errors", []))
        except Exception as exc:
            logger.debug("Skipping frame %d (%s): %s", idx, frame.url, exc)
            continue

    return MultiFrameSnapshot(
        modal_found=True,
        fields=combined_fields[:75],
        buttons=combined_buttons[:35],
        errors=combined_errors[:15],
        frame_by_prefix=frame_by_prefix,
    )


def resolve_frame_for_token(
    page: Page, token: str, frame_by_prefix: dict[str, Frame]
) -> Frame:
    """Resolve the Playwright Frame owning a prefixed token like `f1_jh_field_0`."""
    if "_" in token and token.startswith("f"):
        prefix = token.split("_", 1)[0] + "_"
        if prefix in frame_by_prefix:
            return frame_by_prefix[prefix]
    return page.main_frame


def resolve_frame_locator(
    page: Page,
    *,
    attr_name: str,
    token: str,
    frame_by_prefix: dict[str, Frame],
) -> tuple[Frame, Locator]:
    frame = resolve_frame_for_token(page, token, frame_by_prefix)
    return frame, frame.locator(f"[{attr_name}='{token}']").first
