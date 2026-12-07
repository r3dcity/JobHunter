"""Factuality and layout guardrails for Gemini-tailored CVs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

from jobhunter.cv.docx_parser import ParsedCV

YEAR_PATTERN = re.compile(r"\b(19\d{2}|20\d{2})\b")


@dataclass
class VerificationResult:
    passed: bool
    warnings: list[str] = field(default_factory=list)
    rejected_ids: list[str] = field(default_factory=list)

    @property
    def rejected_indices(self) -> list[str]:
        return self.rejected_ids


def verify_tailored_replacements(
    parsed_cv: ParsedCV,
    replacements: dict[str, str] | dict[int, str],
) -> VerificationResult:
    """Reject edits that fabricate calendar years, alter protected lines, or excessively bloat length."""
    block_map = {b.block_id: b for b in parsed_cv.blocks}
    source_years = set(YEAR_PATTERN.findall(parsed_cv.full_text))

    warnings: list[str] = []
    rejected_ids: list[str] = []

    for raw_key, new_text in replacements.items():
        block_id = f"p:{raw_key}" if isinstance(raw_key, int) or str(raw_key).isdigit() else str(raw_key)
        if block_id not in block_map:
            warnings.append(f"Rejected edit to non-editable/protected block {block_id}.")
            rejected_ids.append(block_id)
            continue

        block = block_map[block_id]
        original = block.text
        cleaned_new = new_text.strip()
        if not cleaned_new:
            warnings.append(f"Rejected empty replacement for block {block_id}.")
            rejected_ids.append(block_id)
            continue

        # Ensure no fabricated employment/graduation calendar years (e.g. 1999) were introduced.
        # Allow tech-version numbers that happen to look like years only if already in CV.
        new_years = set(YEAR_PATTERN.findall(cleaned_new))
        invented_years = new_years - source_years
        if invented_years:
            warnings.append(
                f"Rejected block {block_id}: invented year(s) {sorted(invented_years)}."
            )
            rejected_ids.append(block_id)
            continue

        # Allow generous room on short Skills lines while blocking multi-paragraph bloat
        max_len = (
            max(int(len(original) * 2.2), len(original) + 180)
            if block.section == "skills"
            else max(int(len(original) * 1.65), len(original) + 120)
        )
        if len(cleaned_new) > max_len:
            warnings.append(f"Rejected block {block_id}: replacement too long vs original.")
            rejected_ids.append(block_id)
            continue

    return VerificationResult(
        passed=len(rejected_ids) == 0,
        warnings=warnings,
        rejected_ids=rejected_ids,
    )


def verify_pdf_page_count(pdf_path: Path, max_pages: int = 2) -> tuple[bool, int]:
    """Return (within_limit, page_count) for a rendered PDF."""
    reader = PdfReader(str(pdf_path))
    count = len(reader.pages)
    return (count <= max_pages, count)
