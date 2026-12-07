"""Parses a .docx Master CV into indexed editable blocks while preserving document styling."""

from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from pydantic import BaseModel, Field

SECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("summary", re.compile(r"^(professional\s+)?(summary|profile|about(\s+me)?|objective)\b", re.I)),
    ("skills", re.compile(r"^(technical\s+)?(skills|competencies|technologies|tech\s+stack)\b", re.I)),
    ("experience", re.compile(r"^(work\s+|professional\s+)?(experience|employment|career)\b", re.I)),
    ("projects", re.compile(r"^(selected\s+|key\s+)?projects\b", re.I)),
    ("education", re.compile(r"^education\b", re.I)),
    ("certifications", re.compile(r"^certifications?\b", re.I)),
]


class EditableBlock(BaseModel):
    paragraph_index: int
    section: str
    is_bullet: bool
    text: str


class ParsedCV(BaseModel):
    source_path: str
    full_text: str
    blocks: list[EditableBlock] = Field(default_factory=list)
    protected_lines: list[str] = Field(default_factory=list)


def _detect_section_heading(text: str) -> str | None:
    cleaned = text.strip().rstrip(":")
    if len(cleaned) > 60:
        return None
    for section_name, pattern in SECTION_PATTERNS:
        if pattern.match(cleaned):
            return section_name
    return None


def _is_bullet_paragraph(paragraph: object) -> bool:
    style = getattr(paragraph, "style", None)
    style_name = (getattr(style, "name", "") or "").lower()
    text = getattr(paragraph, "text", "").strip()
    if "list" in style_name or "bullet" in style_name:
        return True
    return text.startswith(("-", "•", "*", "▪", "–"))


def parse_docx_cv(docx_path: Path) -> ParsedCV:
    """Extract structured editable blocks from a .docx CV."""
    doc = Document(str(docx_path))
    current_section = "header"
    blocks: list[EditableBlock] = []
    protected_lines: list[str] = []
    all_lines: list[str] = []

    for idx, para in enumerate(doc.paragraphs):
        text = para.text.strip()
        if not text:
            continue
        all_lines.append(text)

        detected = _detect_section_heading(text)
        if detected is not None:
            current_section = detected
            protected_lines.append(text)
            continue

        is_bullet = _is_bullet_paragraph(para)

        # Protect header, education, certifications, and non-bullet experience lines (employers/dates)
        if current_section in {"header", "education", "certifications"}:
            protected_lines.append(text)
            continue

        if current_section in {"experience", "projects"} and not is_bullet:
            protected_lines.append(text)
            continue

        if current_section in {"summary", "skills", "experience", "projects"}:
            blocks.append(
                EditableBlock(
                    paragraph_index=idx,
                    section=current_section,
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
    replacements: dict[int, str],
) -> Path:
    """Clone the Master .docx and replace targeted paragraph texts while preserving run formatting."""
    doc = Document(str(master_docx_path))
    for idx, new_text in replacements.items():
        if idx < 0 or idx >= len(doc.paragraphs):
            continue
        para = doc.paragraphs[idx]
        if not para.runs:
            para.text = new_text
            continue
        # Preserve the formatting of the first run and clear trailing runs
        para.runs[0].text = new_text
        for extra_run in para.runs[1:]:
            extra_run.text = ""

    output_docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_docx_path))
    return output_docx_path
