"""Downloads and caches the Master CV (.docx) from Google Drive."""

from __future__ import annotations

import hashlib
import io
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from googleapiclient.http import MediaIoBaseDownload

from jobhunter.db.repository import Repository

logger = logging.getLogger(__name__)

GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@dataclass
class MasterCVDownload:
    local_path: Path
    checksum: str
    updated: bool


class MasterCVFetcher:
    """Fetches the user's Master CV (.docx) from Google Drive when its revision changes."""

    def __init__(self, drive_service: Any, repo: Repository, target_dir: Path) -> None:
        self.drive = drive_service
        self.repo = repo
        self.target_dir = target_dir
        self.target_dir.mkdir(parents=True, exist_ok=True)

    def sync_master_cv(self, file_id: str) -> MasterCVDownload:
        """Download Master CV from Drive if missing locally or modified in Drive."""
        meta = (
            self.drive.files()
            .get(fileId=file_id, fields="id,name,mimeType,md5Checksum,modifiedTime")
            .execute()
        )
        remote_checksum = meta.get("md5Checksum") or meta.get("modifiedTime", "")
        mime_type = meta.get("mimeType", "")
        state = self.repo.get_master_cv_state(file_id)

        if state and state.checksum == remote_checksum and Path(state.local_docx_path).exists():
            logger.info("Master CV up to date (checksum=%s)", remote_checksum)
            return MasterCVDownload(
                local_path=Path(state.local_docx_path),
                checksum=remote_checksum,
                updated=False,
            )

        local_path = self.target_dir / "master_cv.docx"
        if mime_type == GOOGLE_DOC_MIME:
            request = self.drive.files().export_media(fileId=file_id, mimeType=DOCX_MIME)
        else:
            request = self.drive.files().get_media(fileId=file_id)

        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

        raw_bytes = buf.getvalue()
        local_path.write_bytes(raw_bytes)
        computed_checksum = remote_checksum or hashlib.md5(raw_bytes).hexdigest()

        self.repo.save_master_cv_state(
            drive_file_id=file_id,
            checksum=computed_checksum,
            local_docx_path=str(local_path),
        )
        logger.info("Downloaded updated Master CV to %s (checksum=%s)", local_path, computed_checksum)
        return MasterCVDownload(local_path=local_path, checksum=computed_checksum, updated=True)
