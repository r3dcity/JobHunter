"""Converts tailored .docx files into ATS-safe PDFs using LibreOffice or Microsoft Word (Windows)."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

COMMON_SOFFICE_PATHS = [
    Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
    Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
    Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
]


def _find_soffice() -> str | None:
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for candidate in COMMON_SOFFICE_PATHS:
        if candidate.exists():
            return str(candidate)
    return None


def _convert_with_ms_word_windows(docx_path: Path, pdf_path: Path) -> bool:
    """Fallback on Windows using installed Microsoft Word COM automation via PowerShell."""
    if sys.platform != "win32":
        return False

    src = str(docx_path.resolve()).replace("'", "''")
    dst = str(pdf_path.resolve()).replace("'", "''")
    ps_script = (
        "$ErrorActionPreference = 'Stop'; "
        "$word = New-Object -ComObject Word.Application; "
        "$word.Visible = $false; "
        "try { "
        f"  $doc = $word.Documents.Open('{src}', $false, $true); "
        f"  $doc.SaveAs([ref]'{dst}', [ref]17); "
        "  $doc.Close($false); "
        "} finally { "
        "  $word.Quit(); "
        "}"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if result.returncode == 0 and pdf_path.exists():
        logger.info("Rendered tailored PDF via Microsoft Word: %s", pdf_path)
        return True
    logger.debug("MS Word COM PDF conversion unavailable/failed: %s", result.stderr.strip())
    return False


def convert_docx_to_pdf(docx_path: Path, output_dir: Path | None = None) -> Path:
    """Convert a .docx file to PDF using LibreOffice headless or MS Word on Windows."""
    target_dir = output_dir or docx_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = target_dir / f"{docx_path.stem}.pdf"

    soffice = _find_soffice()
    if soffice:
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
        if not pdf_path.exists():
            raise FileNotFoundError(
                f"Expected rendered PDF at {pdf_path}, but file was not created."
            )
        logger.info("Rendered tailored PDF via LibreOffice: %s", pdf_path)
        return pdf_path

    if _convert_with_ms_word_windows(docx_path, pdf_path):
        return pdf_path

    raise RuntimeError(
        "Neither LibreOffice (`soffice`) nor Microsoft Word is available to render PDFs."
    )
