"""Converts tailored .docx files into ATS-safe PDFs using LibreOffice headless."""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


def convert_docx_to_pdf(docx_path: Path, output_dir: Path | None = None) -> Path:
    """Convert a .docx file to PDF using LibreOffice headless (`soffice`)."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError(
            "LibreOffice (`soffice`) is not installed. Install libreoffice-writer to render PDFs."
        )

    target_dir = output_dir or docx_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        soffice,
        "--headless",
        "--convert-to",
        "pdf",
        "--outdir",
        str(target_dir),
        str(docx_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"LibreOffice PDF conversion failed: {result.stderr.strip()}")

    pdf_path = target_dir / f"{docx_path.stem}.pdf"
    if not pdf_path.exists():
        raise FileNotFoundError(f"Expected rendered PDF at {pdf_path}, but file was not created.")

    logger.info("Rendered tailored PDF: %s", pdf_path)
    return pdf_path
