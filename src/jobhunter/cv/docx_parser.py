"""Parses a .docx Master CV (both body paragraphs and Word tables) into indexed editable blocks."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from docx import Document
from pydantic import BaseModel, Field

SECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "summary",
        re.compile(
            r"^(professional\s+|executive\s+|career\s+)?(summary|profile|about(\s+me)?|overview|objective|rezumat|profil|despre(\s+mine)?)\b",
            re.I,
        ),
    ),
    (
        "skills",
        re.compile(
            r"^(technical\s+|core\s+|key\s+)?(skills|competencies|technologies|tech\s+stack|tools|expertise|areas\s+of\s+expertise|competen[tț]e|abilit[aă][tț]i|tehnologii)\b",
            re.I,
        ),
    ),
    (
        "experience",
        re.compile(
            r"^(work\s+|professional\s+|relevant\s+)?(experience|employment(\s+history)?|career(\s+history)?|work\s+history|experien[tț][aă](\s+profesional[aă])?)\b",
            re.I,
        ),
    ),
    (
        "projects",
        re.compile(
            r"^(selected\s+|key\s+|personal\s+|notable\s+)?(projects|proiecte)\b",
            re.I,
        ),
    ),
    (
        "education",
        re.compile(
            r"^(education|academic(\s+background)?|educa[tț]ie|studii)\b",
            re.I,
        ),
    ),
    (
        "certifications",
        re.compile(
            r"^(certifications?|certificates?|licenses?|training|certific[aă]ri|cursuri|languages|limbi(\s+str[aă]ine)?)\b",
            re.I,
        ),
    ),
]

CONTACT_LINE_RE = re.compile(
    r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|linkedin\.com/|github\.com/|\+?\d[\d\s().-]{7,}\d)",
    re.I,
)

DATE_RANGE_RE = re.compile(
    r"(\b(19|20)\d{2}\s*[-–—/]\s*((19|20)\d{2}|present|current|now|prezent|actual)\b"
    r"|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|ian|iun|iul|noi)[a-zăâîșț.]*\s+(19|20)\d{2}\b)",
    re.I,
)


class EditableBlock(BaseModel):
    block_id: str
    section: str
    is_bullet: bool
    text: str


class ParsedCV(BaseModel):
    source_path: str
    full_text: str
    blocks: list[EditableBlock] = Field(default_factory=list)
    protected_lines: list[str] = Field(default_factory=list)


def _iter_table_paragraphs(table: Any, prefix: str, seen_tcs: set[int]) -> Iterator[tuple[str, Any]]:
    for r_idx, row in enumerate(table.rows):
        for c_idx, cell in enumerate(row.cells):
            tc_ptr = id(cell._tc)
            if tc_ptr in seen_tcs:
                continue
            seen_tcs.add(tc_ptr)
            for p_idx, para in enumerate(cell.paragraphs):
                yield f"{prefix}:{r_idx}:{c_idx}:{p_idx}", para
            for nt_idx, nested in enumerate(cell.tables):
                yield from _iter_table_paragraphs(
                    nested, f"{prefix}:{r_idx}:{c_idx}:nt{nt_idx}", seen_tcs
                )


def iter_all_docx_paragraphs(doc: Any) -> Iterator[tuple[str, Any]]:
    """Yield (block_id, paragraph) across both top-level paragraphs and all Word tables."""
    for idx, para in enumerate(doc.paragraphs):
        yield f"p:{idx}", para

    seen_tcs: set[int] = set()
    for t_idx, table in enumerate(doc.tables):
        yield from _iter_table_paragraphs(table, f"t:{t_idx}", seen_tcs)


def _detect_section_heading(text: str) -> str | None:
    cleaned = re.sub(r"^[\s•\-–—|:#*]+|[\s:|#*]+$", "", text.strip())
    if not cleaned or len(cleaned) > 55:
        return None
    for section_name, pattern in SECTION_PATTERNS:
        if pattern.match(cleaned):
            # Avoid misclassifying a long sentence like "Experience with Java and Spring Boot..."
            if len(cleaned.split()) <= 5:
                return section_name
    return None


def _has_xml_numbering(paragraph: Any) -> bool:
    """Detect native Word / Google-Docs bulleted or numbered lists stored in <w:numPr>."""
    try:
        p_el = getattr(paragraph, "_p", None)
        if p_el is not None and p_el.pPr is not None and p_el.pPr.numPr is not None:
            return True
    except Exception:
        pass
    return False


def _is_bullet_paragraph(paragraph: Any) -> bool:
    if _has_xml_numbering(paragraph):
        return True
    style = getattr(paragraph, "style", None)
    style_name = (getattr(style, "name", "") or "").lower()
    text = getattr(paragraph, "text", "").strip()
    if "list" in style_name or "bullet" in style_name:
        return True
    return text.startswith(("-", "•", "*", "▪", "–", "—", "→", "➢", "✓", "·"))


def _is_employer_or_date_header(text: str, is_bullet: bool) -> bool:
    """Return True for short employer/role/date title lines that must never be altered."""
    if is_bullet:
        return False
    if len(text) <= 115 and DATE_RANGE_RE.search(text):
        return True
    # Short standalone role/company subheaders (e.g., "Senior Java Developer | Acme Corp")
    if len(text) <= 65 and not text.endswith(".") and (":" not in text):
        return True
    return False


def parse_docx_cv(docx_path: Path) -> ParsedCV:
    """Extract structured editable blocks from a .docx CV (supports paragraphs, XML lists & tables)."""
    doc = Document(str(docx_path))
    current_section = "header"
    blocks: list[EditableBlock] = []
    protected_lines: list[str] = []
    all_lines: list[str] = []

    for non_empty_idx, (block_id, para) in enumerate(iter_all_docx_paragraphs(doc)):
        text = para.text.strip()
        if not text:
            continue
        all_lines.append(text)

        detected = _detect_section_heading(text)
        if detected is not None:
            current_section = detected
            protected_lines.append(text)
            continue

        # Always protect contact details and top candidate name line
        if CONTACT_LINE_RE.search(text) or (current_section == "header" and non_empty_idx == 0 and len(text) < 60):
            protected_lines.append(text)
            continue

        is_bullet = _is_bullet_paragraph(para)

        if current_section in {"education", "certifications"}:
            protected_lines.append(text)
            continue

        if current_section == "header":
            # Untitled summary/profile paragraph right below candidate header
            if len(text) >= 65 and not DATE_RANGE_RE.search(text):
                blocks.append(
                    EditableBlock(
                        block_id=block_id,
                        section="summary",
                        is_bullet=is_bullet,
                        text=text,
                    )
                )
            else:
                protected_lines.append(text)
            continue

        if current_section in {"experience", "projects"}:
            if _is_employer_or_date_header(text, is_bullet):
                protected_lines.append(text)
                continue
            blocks.append(
                EditableBlock(
                    block_id=block_id,
                    section=current_section,
                    is_bullet=is_bullet,
                    text=text,
                )
            )
            continue

        if current_section in {"summary", "skills"}:
            blocks.append(
                EditableBlock(
                    block_id=block_id,
                    section=current_section,
                    is_bullet=is_bullet,
                    text=text,
                )
            )

    # Safety fallback for CVs with non-standard/custom section titles
    if not blocks:
        for non_empty_idx, (block_id, para) in enumerate(iter_all_docx_paragraphs(doc)):
            text = para.text.strip()
            if not text or non_empty_idx == 0 or CONTACT_LINE_RE.search(text):
                continue
            is_bullet = _is_bullet_paragraph(para)
            if is_bullet or (len(text) >= 60 and not DATE_RANGE_RE.search(text)):
                blocks.append(
                    EditableBlock(
                        block_id=block_id,
                        section="experience" if is_bullet else "summary",
                        is_bullet=is_bullet,
                        text=text,
                    )
                )

    return ParsedCV(
        source_path=str(docx_path),
        full_text="\n".join(all_lines),
        blocks=blocks,
        protected_lines=protected_lines,
    )


def apply_edits_to_docx(
    master_docx_path: Path,
    output_docx_path: Path,
    replacements: dict[str, str] | dict[int, str],
) -> Path:
    """Clone the Master .docx and replace targeted paragraph texts while preserving run formatting."""
    normalized: dict[str, str] = {
        (f"p:{k}" if isinstance(k, int) or str(k).isdigit() else str(k)): v
        for k, v in replacements.items()
    }

    doc = Document(str(master_docx_path))
    for block_id, para in iter_all_docx_paragraphs(doc):
        if block_id not in normalized:
            continue
        new_text = normalized[block_id]
        if not para.runs:
            para.text = new_text
            continue

        # Preserve bold "Category: " prefix when followed by non-bold run(s) (common in Skills sections)
        if (
            len(para.runs) >= 2
            and para.runs[0].bold
            and not para.runs[1].bold
            and ":" in new_text[:35]
        ):
            prefix, rest = new_text.split(":", 1)
            para.runs[0].text = f"{prefix}:"
            para.runs[1].text = rest if rest.startswith(" ") else f" {rest}"
            for extra_run in para.runs[2:]:
                extra_run.text = ""
        else:
            para.runs[0].text = new_text
            for extra_run in para.runs[1:]:
                extra_run.text = ""

    output_docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_docx_path))
    return output_docx_path
