"""Factuality and layout guardrails for Gemini-tailored CVs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

from jobhunter.cv.docx_parser import ParsedCV

YEAR_PATTERN = re.compile(r"\b(19\d{2}|20\d{2})\b")
NUMBER_METRIC_PATTERN = re.compile(r"\b\d+(?:\.\d+)?%?\b")


@dataclass
class VerificationResult:
    passed: bool
    warnings: list[str] = field(default_factory=list)
    rejected_indices: list[int] = field(default_factory=list)


def verify_tailored_replacements(
    parsed_cv: ParsedCV,
    replacements: dict[int, str],
) -> VerificationResult:
    """Reject edits that fabricate years/dates, alter protected lines, or excessively bloat length."""
    block_map = {b.paragraph_index: b for b in parsed_cv.blocks}
    source_years = set(YEAR_PATTERN.findall(parsed_cv.full_text))

    warnings: list[str] = []
    rejected_indices: list[int] = []

    for idx, new_text in replacements.items():
        if idx not in block_map:
            warnings.append(f"Rejected edit to non-editable/protected paragraph index {idx}.")
            rejected_indices.append(idx)
            continue

        original = block_map[idx].text
        cleaned_new = new_text.strip()
        if not cleaned_new:
            warnings.append(f"Rejected empty replacement for paragraph {idx}.")
            rejected_indices.append(idx)
            continue

        # Ensure no fabricated calendar years were introduced
        new_years = set(YEAR_PATTERN.findall(cleaned_new))
        invented_years = new_years - source_years
        if invented_years:
            warnings.append(
                f"Rejected paragraph {idx}: invented year(s) {sorted(invented_years)}."
            )
            rejected_indices.append(idx)
            continue

        # Prevent extreme bullet bloat that would overflow page count
        if len(cleaned_new) > max(int(len(original) * 1.45), len(original) + 80):
            warnings.append(f"Rejected paragraph {idx}: replacement too long vs original.")
            rejected_indices.append(idx)
            continue

    return VerificationResult(
        passed=len(rejected_indices) == 0,
        warnings=warnings,
        rejected_indices=rejected_indices,
    )


def verify_pdf_page_count(pdf_path: Path, max_pages: int = 2) -> tuple[bool, int]:
    """Return (within_limit, page_count) for a rendered PDF."""
    reader = PdfReader(str(pdf_path))
    count = len(reader.pages)
    return (count <= max_pages, count)
