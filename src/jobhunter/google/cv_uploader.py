"""Uploads tailored CV PDFs to Google Drive and returns shareable file links."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from googleapiclient.http import MediaFileUpload

logger = logging.getLogger(__name__)


@dataclass
class UploadedCV:
    file_id: str
    web_view_link: str


class TailoredCVUploader:
    """Uploads tailored PDF CVs into the configured Google Drive folder."""

    def __init__(self, drive_service: Any, folder_id: str) -> None:
        self.drive = drive_service
        self.folder_id = folder_id

    def upload_pdf(self, pdf_path: Path, display_name: str | None = None) -> UploadedCV:
        metadata: dict[str, Any] = {"name": display_name or pdf_path.name}
        if self.folder_id:
            metadata["parents"] = [self.folder_id]

        mimetype = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if pdf_path.suffix.lower() == ".docx"
            else "application/pdf"
        )
        media = MediaFileUpload(str(pdf_path), mimetype=mimetype, resumable=True)
        created = (
            self.drive.files()
            .create(body=metadata, media_body=media, fields="id,webViewLink")
            .execute()
        )
        file_id = created["id"]
        link = created.get("webViewLink", f"https://drive.google.com/file/d/{file_id}/view")
        logger.info("Uploaded tailored CV %s -> %s", pdf_path.name, link)
        return UploadedCV(file_id=file_id, web_view_link=link)
