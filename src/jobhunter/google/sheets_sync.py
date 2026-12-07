"""Single live Google Sheet synchronization (append new rows and update statuses in place)."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

from jobhunter.db.models import Application
from jobhunter.db.repository import Repository

logger = logging.getLogger(__name__)

SHEET_HEADERS = [
    "Application ID",
    "Applied At",
    "Company",
    "Role Title",
    "Location",
    "Platform",
    "Job URL",
    "Fit Score",
    "Tailored CV",
    "Status",
    "Last Email At",
    "Email Summary",
    "Gmail Link",
    "Action / Notes",
]


def _fmt_dt(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.strftime("%Y-%m-%d %H:%M UTC")


def application_to_row(app: Application) -> list[str]:
    return [
        app.application_id,
        _fmt_dt(app.applied_at),
        app.company,
        app.role_title,
        app.location,
        app.platform,
        app.external_url or app.job_url,
        str(app.fit_score),
        app.tailored_cv_drive_url,
        app.status.value,
        _fmt_dt(app.last_email_at),
        app.last_email_summary,
        app.gmail_thread_url,
        app.notes,
    ]


class GoogleSheetsTracker:
    """Maintains a single live Google Sheet in Google Drive without creating duplicate files."""

    def __init__(
        self,
        sheets_service: Any,
        repo: Repository,
        sheet_id: str,
        tab_name: str = "Applications",
    ) -> None:
        self.sheets = sheets_service
        self.repo = repo
        self.sheet_id = sheet_id
        self.tab_name = tab_name

    def ensure_headers(self) -> None:
        """Ensure row 1 contains the canonical tracker headers."""
        range_a1 = f"{self.tab_name}!A1:N1"
        resp = (
            self.sheets.spreadsheets()
            .values()
            .get(spreadsheetId=self.sheet_id, range=range_a1)
            .execute()
        )
        values = resp.get("values", [])
        if not values or values[0] != SHEET_HEADERS:
            self.sheets.spreadsheets().values().update(
                spreadsheetId=self.sheet_id,
                range=range_a1,
                valueInputOption="USER_ENTERED",
                body={"values": [SHEET_HEADERS]},
            ).execute()
            logger.info("Initialized Google Sheet headers on tab '%s'", self.tab_name)

    def sync_application(self, app: Application) -> int:
        """Upsert an application row into the Google Sheet and cache its row index."""
        row_values = application_to_row(app)
        row_index = app.sheet_row_index

        if row_index is None:
            row_index = self._find_row_index_by_app_id(app.application_id)

        if row_index is not None:
            range_a1 = f"{self.tab_name}!A{row_index}:N{row_index}"
            self.sheets.spreadsheets().values().update(
                spreadsheetId=self.sheet_id,
                range=range_a1,
                valueInputOption="USER_ENTERED",
                body={"values": [row_values]},
            ).execute()
        else:
            range_a1 = f"{self.tab_name}!A:N"
            result = (
                self.sheets.spreadsheets()
                .values()
                .append(
                    spreadsheetId=self.sheet_id,
                    range=range_a1,
                    valueInputOption="USER_ENTERED",
                    insertDataOption="INSERT_ROWS",
                    body={"values": [row_values]},
                )
                .execute()
            )
            updated_range = result.get("updates", {}).get("updatedRange", "")
            row_index = self._extract_row_number(updated_range)

        if row_index is not None and row_index != app.sheet_row_index:
            self.repo.update_application(app.application_id, sheet_row_index=row_index)

        return row_index or 0

    def _find_row_index_by_app_id(self, application_id: str) -> int | None:
        resp = (
            self.sheets.spreadsheets()
            .values()
            .get(spreadsheetId=self.sheet_id, range=f"{self.tab_name}!A:A")
            .execute()
        )
        col_a = resp.get("values", [])
        for idx, row in enumerate(col_a, start=1):
            if row and row[0] == application_id:
                return idx
        return None

    @staticmethod
    def _extract_row_number(updated_range: str) -> int | None:
        # e.g. "Applications!A12:N12" -> 12
        match = re.search(r"![A-Z]+(\d+):", updated_range)
        if not match:
            match = re.search(r"![A-Z]+(\d+)$", updated_range)
        return int(match.group(1)) if match else None
