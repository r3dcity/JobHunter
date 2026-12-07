"""Tests for single live Google Sheets tracker sync."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jobhunter.db.models import ApplicationStatus
from jobhunter.db.repository import Repository
from jobhunter.google.sheets_sync import SHEET_HEADERS, GoogleSheetsTracker


class _Exec:
    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def execute(self) -> dict[str, Any]:
        return self._data


class FakeSheetsService:
    def __init__(self) -> None:
        self.rows: list[list[str]] = []
        self.updates: list[tuple[str, list[list[str]]]] = []
        self.appends: list[list[str]] = []

    def spreadsheets(self) -> FakeSheetsService:
        return self

    def values(self) -> FakeSheetsService:
        return self

    def get(self, spreadsheetId: str, range: str) -> _Exec:
        if range.endswith("!A1:N1"):
            return _Exec({"values": [self.rows[0]] if self.rows else []})
        if range.endswith("!A:A"):
            return _Exec({"values": [[r[0]] for r in self.rows]})
        return _Exec({"values": self.rows})

    def update(self, spreadsheetId: str, range: str, valueInputOption: str, body: dict[str, Any]) -> _Exec:
        vals = body["values"]
        self.updates.append((range, vals))
        if range.endswith("!A1:N1"):
            if self.rows:
                self.rows[0] = vals[0]
            else:
                self.rows.append(vals[0])
        else:
            row_num = int(range.split("!A")[1].split(":")[0])
            while len(self.rows) < row_num:
                self.rows.append([])
            self.rows[row_num - 1] = vals[0]
        return _Exec({"updatedRange": range})

    def append(
        self,
        spreadsheetId: str,
        range: str,
        valueInputOption: str,
        insertDataOption: str,
        body: dict[str, Any],
    ) -> _Exec:
        row = body["values"][0]
        self.rows.append(row)
        self.appends.append(row)
        row_num = len(self.rows)
        return _Exec({"updates": {"updatedRange": f"Applications!A{row_num}:N{row_num}"}})


def test_sheets_tracker_appends_then_updates_in_place(tmp_path: Path) -> None:
    repo = Repository(f"sqlite:///{tmp_path / 'sheets.db'}")
    fake_sheets = FakeSheetsService()
    tracker = GoogleSheetsTracker(fake_sheets, repo, sheet_id="sheet123", tab_name="Applications")

    tracker.ensure_headers()
    assert fake_sheets.rows[0] == SHEET_HEADERS

    app = repo.upsert_application(
        linkedin_job_id="9001",
        company="Datadog",
        role_title="Platform Engineer",
        job_url="https://linkedin.com/jobs/view/9001",
        status=ApplicationStatus.APPLIED,
    )
    row_idx = tracker.sync_application(app)
    assert row_idx == 2
    assert len(fake_sheets.appends) == 1

    updated = repo.update_application(
        app.application_id,
        status=ApplicationStatus.INTERVIEW,
        last_email_summary="Phone screen scheduled",
    )
    row_idx_2 = tracker.sync_application(updated)
    assert row_idx_2 == 2
    assert len(fake_sheets.appends) == 1  # Updated in place, no duplicate row
    assert fake_sheets.rows[1][9] == "Interview"
    assert fake_sheets.rows[1][11] == "Phone screen scheduled"
