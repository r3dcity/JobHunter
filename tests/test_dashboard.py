"""Tests for DashboardRuntimeState, DashboardLogHandler, and DashboardServer HTTP/JSON endpoints."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from jobhunter.dashboard.server import DashboardServer
from jobhunter.dashboard.state import DashboardRuntimeState
from jobhunter.db.models import ApplicationStatus
from jobhunter.db.repository import Repository


def test_dashboard_server_snapshot_and_triggers(tmp_path: Path) -> None:
    repo = Repository(f"sqlite:///{tmp_path / 'dash.db'}")
    repo.upsert_application(
        linkedin_job_id="7771",
        company="Endava",
        role_title="Java Backend Developer",
        job_url="https://www.linkedin.com/jobs/view/7771/",
        fit_score=89,
        status=ApplicationStatus.APPLIED,
    )
    repo.upsert_application(
        linkedin_job_id="7772",
        company="UiPath",
        role_title="Senior Software Engineer",
        job_url="https://www.linkedin.com/jobs/view/7772/",
        fit_score=93,
        status=ApplicationStatus.INTERVIEW,
    )

    state = DashboardRuntimeState()
    state.configure(mode="daemon", dry_run=False, adapt_cv=True, daily_cap=15)
    state.set_phase(
        "Applying (LinkedIn Easy Apply)",
        "Filling screening questions for Endava",
        profile="Backend Remote",
        job={"job_id": "7771", "company": "Endava", "role_title": "Java Backend Developer", "fit_score": 89},
    )
    state.set_cooldown(18.0)
    state.add_event(level="INFO", source="easy_apply", message="Opened Easy Apply modal")

    triggered = {"apply": 0}
    state.set_triggers(on_apply=lambda: (triggered.__setitem__("apply", 1) or True))

    server = DashboardServer(repo=repo, host="127.0.0.1", port=0, state=state)
    assert server.start() is True
    assert server._httpd is not None
    port = server._httpd.server_address[1]

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as resp:
            html = resp.read().decode("utf-8")
            assert "JobHunter Operations" in html

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/snapshot") as resp:
            snap = json.loads(resp.read().decode("utf-8"))
            assert snap["stats"]["total_applied"] == 2
            assert snap["stats"]["positive_responses"] == 1
            assert snap["stats"]["interviews"] == 1
            assert snap["runtime"]["cooldown_until_epoch"] is not None
            assert len(snap["events"]) == 1
            assert len(snap["applications"]) == 2

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/trigger/apply",
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            assert res["ok"] is True
            assert triggered["apply"] == 1
    finally:
        server.stop()
