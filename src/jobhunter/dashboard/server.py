"""Zero-dependency HTTP + SSE server serving the live HTML/CSS/JS JobHunter dashboard."""

from __future__ import annotations

import json
import logging
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from jobhunter.dashboard.state import DashboardRuntimeState, dashboard_state
from jobhunter.db.models import Application, ApplicationStatus
from jobhunter.db.repository import Repository

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"

APPLIED_STATUSES = {
    ApplicationStatus.APPLIED,
    ApplicationStatus.APPLIED_CONFIRMED,
    ApplicationStatus.ASSESSMENT,
    ApplicationStatus.INTERVIEW,
    ApplicationStatus.ACTION_REQUIRED,
    ApplicationStatus.OFFER,
    ApplicationStatus.REJECTED,
    ApplicationStatus.GHOSTED,
}

POSITIVE_STATUSES = {
    ApplicationStatus.ASSESSMENT,
    ApplicationStatus.INTERVIEW,
    ApplicationStatus.ACTION_REQUIRED,
    ApplicationStatus.OFFER,
}


def _serialize_app(app: Application) -> dict[str, Any]:
    return {
        "application_id": app.application_id,
        "linkedin_job_id": app.linkedin_job_id,
        "company": app.company,
        "role_title": app.role_title,
        "location": app.location,
        "platform": app.platform,
        "job_url": app.external_url or app.job_url,
        "linkedin_url": app.job_url,
        "fit_score": app.fit_score,
        "fit_reasoning": app.fit_reasoning,
        "status": app.status.value,
        "applied_at": app.applied_at.isoformat() if app.applied_at else None,
        "updated_at": app.updated_at.isoformat() if app.updated_at else None,
        "cv_url": app.tailored_cv_drive_url,
        "last_email_summary": app.last_email_summary,
        "gmail_url": app.gmail_thread_url,
        "notes": app.notes,
    }


def build_dashboard_payload(
    repo: Repository,
    state: DashboardRuntimeState,
    since_id: int = 0,
    limit_apps: int = 80,
) -> dict[str, Any]:
    runtime, new_events = state.snapshot_runtime(since_event_id=since_id)
    all_apps = repo.list_applications()
    applied_today = repo.count_applications_today()

    total_applied = sum(1 for a in all_apps if a.status in APPLIED_STATUSES)
    dry_run_ready = sum(1 for a in all_apps if a.status == ApplicationStatus.DRY_RUN_READY)
    positive = sum(1 for a in all_apps if a.status in POSITIVE_STATUSES)
    interviews = sum(1 for a in all_apps if a.status == ApplicationStatus.INTERVIEW)
    assessments = sum(1 for a in all_apps if a.status == ApplicationStatus.ASSESSMENT)
    offers = sum(1 for a in all_apps if a.status == ApplicationStatus.OFFER)
    rejected = sum(1 for a in all_apps if a.status == ApplicationStatus.REJECTED)
    manual_needed = sum(
        1 for a in all_apps if a.status == ApplicationStatus.ACTION_NEEDED_MANUAL
    )
    skipped = sum(1 for a in all_apps if a.status == ApplicationStatus.SKIPPED_LOW_MATCH)

    stats = {
        "applied_today": applied_today,
        "daily_cap": runtime["daily_cap"],
        "total_applied": total_applied,
        "dry_run_ready": dry_run_ready,
        "positive_responses": positive,
        "interviews": interviews,
        "assessments": assessments,
        "offers": offers,
        "rejected": rejected,
        "manual_needed": manual_needed,
        "skipped_low_match": skipped,
        "total_tracked": len(all_apps),
    }

    return {
        "runtime": runtime,
        "stats": stats,
        "events": new_events,
        "applications": [_serialize_app(a) for a in all_apps[:limit_apps]],
    }


class DashboardServer:
    """Embeddable background HTTP + SSE server for the JobHunter live dashboard."""

    def __init__(
        self,
        *,
        repo: Repository,
        host: str = "0.0.0.0",
        port: int = 8765,
        state: DashboardRuntimeState = dashboard_state,
    ) -> None:
        self.repo = repo
        self.host = host
        self.port = port
        self.state = state
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        handler_cls = self._make_handler()
        try:
            httpd = ThreadingHTTPServer((self.host, self.port), handler_cls)
            httpd.daemon_threads = True
        except OSError as exc:
            logger.warning(
                "Dashboard port %s:%d already in use (%s); continuing without starting duplicate UI server.",
                self.host,
                self.port,
                exc,
            )
            return False

        self._httpd = httpd
        self._thread = threading.Thread(
            target=httpd.serve_forever,
            name="jobhunter-dashboard",
            daemon=True,
        )
        self._thread.start()
        display_host = "localhost" if self.host in {"0.0.0.0", "127.0.0.1"} else self.host
        logger.info("Live Web Dashboard running at http://%s:%d", display_host, self.port)
        return True

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        repo = self.repo
        state = self.state

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                # Suppress per-poll HTTP access logs from cluttering console
                return

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path

                if path in {"/", "/index.html"}:
                    self._serve_static("index.html", "text/html; charset=utf-8")
                    return
                if path == "/styles.css":
                    self._serve_static("styles.css", "text/css; charset=utf-8")
                    return
                if path == "/app.js":
                    self._serve_static("app.js", "application/javascript; charset=utf-8")
                    return
                if path == "/api/snapshot":
                    qs = parse_qs(parsed.query)
                    since_raw = (qs.get("since_id") or ["0"])[0]
                    since_id = int(since_raw) if since_raw.isdigit() else 0
                    payload = build_dashboard_payload(repo, state, since_id=since_id)
                    self._send_json(HTTPStatus.OK, payload)
                    return
                if path == "/api/stream":
                    self._serve_sse()
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

            def do_POST(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path == "/api/trigger/apply":
                    ok, msg = state.trigger_apply()
                    status = HTTPStatus.OK if ok else HTTPStatus.CONFLICT
                    self._send_json(status, {"ok": ok, "message": msg})
                    return
                if parsed.path == "/api/trigger/gmail":
                    ok, msg = state.trigger_gmail()
                    status = HTTPStatus.OK if ok else HTTPStatus.CONFLICT
                    self._send_json(status, {"ok": ok, "message": msg})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

            def _serve_static(self, filename: str, content_type: str) -> None:
                target = STATIC_DIR / filename
                if not target.exists():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Missing {filename}"})
                    return
                body = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(body)

            def _send_json(self, status: HTTPStatus, data: dict[str, Any]) -> None:
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _serve_sse(self) -> None:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()

                last_seen_id = 0
                try:
                    while True:
                        payload = build_dashboard_payload(repo, state, since_id=last_seen_id)
                        if payload["events"]:
                            last_seen_id = payload["events"][-1]["id"]
                        frame = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                        self.wfile.write(frame)
                        self.wfile.flush()
                        time.sleep(1.5)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

        return Handler


def start_dashboard_background(
    *,
    repo: Repository,
    host: str = "0.0.0.0",
    port: int = 8765,
) -> DashboardServer | None:
    server = DashboardServer(repo=repo, host=host, port=port)
    if server.start():
        return server
    return None
