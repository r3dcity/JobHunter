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

  let rootContainer = document;
  if (scopeToModal) {
    rootContainer = getModalRoot();
    if (!rootContainer) {
      return { modal_found: false, fields: [], buttons: [], errors: [] };
    }
  }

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
        return MultiFrameSnapshot(
            modal_found=bool(raw.get("modal_found")),
            fields=raw.get("fields", []),
            buttons=raw.get("buttons", []),
            errors=raw.get("errors", []),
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
