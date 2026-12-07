"""Tests for the read-only FastAPI dashboard API, TelemetryHub, and RateLimiter cooldown hook."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.config import Settings
from jobhunter.db.models import ApplicationStatus
from jobhunter.db.repository import Repository
from jobhunter.web.server import create_app


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test_web.db'}",
        data_dir=tmp_path / "data",
        browser_user_data_dir=tmp_path / "data" / "browser_profile",
        dry_run=True,
        daily_application_cap=15,
    )


def test_dashboard_and_applications_read_only_api(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    repo = Repository(settings.database_url)
    repo.upsert_application(
        linkedin_job_id="1001",
        company="Stripe",
        role_title="Backend Engineer",
        location="Remote",
        job_url="https://linkedin.com/jobs/view/1001",
        status=ApplicationStatus.APPLIED,
        fit_score=91,
    )
    repo.update_application("li-1001", applied_at=datetime.now(timezone.utc), status=ApplicationStatus.APPLIED)
    repo.upsert_application(
        linkedin_job_id="1002",
        company="Datadog",
        role_title="Platform Engineer",
        location="Bucharest",
        job_url="https://linkedin.com/jobs/view/1002",
        status=ApplicationStatus.ACTION_NEEDED_MANUAL,
        fit_score=84,
    )

    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>JobHunter UI</body></html>", encoding="utf-8")

    app = create_app(settings, enable_scheduler=False, frontend_dist_dir=dist_dir)
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}

        dash = client.get("/api/dashboard")
        assert dash.status_code == 200
        body = dash.json()
        assert body["total_applications"] == 2
        assert body["stats"]["applied_today"] == 1
        assert body["status"]["dry_run"] is True
        assert body["status"]["phase"] == "idle"

        filtered = client.get("/api/applications", params={"status": "Applied", "search": "Stripe"})
        assert filtered.status_code == 200
        assert filtered.json()["total"] == 1
        assert filtered.json()["items"][0]["company"] == "Stripe"

        detail = client.get("/api/applications/li-1002")
        assert detail.status_code == 200
        assert detail.json()["company"] == "Datadog"

        # Verify read-only: POST is not allowed
        post_res = client.post("/api/applications")
        assert post_res.status_code == 405

        # Verify SPA fallback serves built index.html
        spa = client.get("/")
        assert spa.status_code == 200
        assert "JobHunter UI" in spa.text


def test_telemetry_hub_countdown_and_actions(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings, enable_scheduler=False)
    hub = app.state.telemetry

    hub.set_phase("applying", "Submitting application to Acme Corp", is_running=True)
    hub.set_countdown("cooldown", "Next Application Cooldown", 18)
    event = hub.emit_action("Applied to Acme Corp", level="success", company="Acme Corp")

    assert hub.status.phase == "applying"
    assert hub.status.is_running is True
    assert hub.status.countdown.kind == "cooldown"
    assert hub.status.countdown.total_seconds == 18
    assert hub.status.countdown.target_at is not None
    assert event.message == "Applied to Acme Corp"
    assert len(hub.recent_actions()) == 1


def test_rate_limiter_cooldown_callback() -> None:
    limiter = RateLimiter(min_between_apps_sec=0, max_between_apps_sec=0)
    captured: list[tuple[float, datetime]] = []

    asyncio.run(
        limiter.between_applications_pause(
            on_cooldown=lambda delay, target: captured.append((delay, target))
        )
    )
    assert len(captured) == 1
    assert captured[0][0] == 0.0
    assert captured[0][1].tzinfo is not None
