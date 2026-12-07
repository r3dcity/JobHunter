"""Read-only FastAPI server & SSE stream for the JobHunter React dashboard."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from jobhunter.config import Settings
from jobhunter.db.models import ApplicationStatus
from jobhunter.db.repository import Repository
from jobhunter.web.runner import JobHunterRunner
from jobhunter.web.schemas import (
    ApplicationOut,
    DashboardPayload,
    DashboardStats,
    EngineStatusSnapshot,
    LiveActionEvent,
)
from jobhunter.web.telemetry import RUNTIME_STATE_KEY, TelemetryHub, serialize_application

DEFAULT_FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


def _format_sse(event_name: str, data: Any) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, default=str)}\n\n"


def _parse_status_filter(raw: str | None) -> ApplicationStatus | None:
    if not raw or raw.lower() == "all":
        return None
    for status in ApplicationStatus:
        if status.value.lower() == raw.lower() or status.name.lower() == raw.lower():
            return status
    raise HTTPException(status_code=400, detail=f"Unknown status filter: {raw}")


def create_app(
    settings: Settings | None = None,
    *,
    enable_scheduler: bool = True,
    dry_run_override: bool | None = None,
    frontend_dist_dir: Path | None = None,
) -> FastAPI:
    """Build the strictly read-only JobHunter FastAPI application."""
    cfg = settings or Settings()
    cfg.ensure_dirs()
    repo = Repository(cfg.database_url)
    effective_dry_run = cfg.dry_run if dry_run_override is None else dry_run_override

    telemetry = TelemetryHub(
        repo=repo,
        dry_run=effective_dry_run,
        adapt_cv=cfg.adapt_cv,
        daily_cap=cfg.daily_application_cap,
    )
    runner = (
        JobHunterRunner(settings=cfg, telemetry=telemetry, dry_run_override=dry_run_override)
        if enable_scheduler
        else None
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        telemetry.bind_loop(asyncio.get_running_loop())
        if runner is not None:
            runner.start()
        try:
            yield
        finally:
            telemetry.close()
            if runner is not None:
                await runner.stop()

    api = FastAPI(
        title="JobHunter Live Monitor",
        description="Strictly read-only live telemetry and application tracker API.",
        version="0.1.0",
        lifespan=lifespan,
    )

    api.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    api.state.repo = repo
    api.state.telemetry = telemetry

    def _effective_status_and_actions() -> tuple[EngineStatusSnapshot, list[LiveActionEvent]]:
        status = telemetry.status
        actions = telemetry.recent_actions()
        # If local runner is idle, check if another CLI process wrote a fresher snapshot
        if not status.is_running:
            raw_blob = repo.get_state(RUNTIME_STATE_KEY)
            if raw_blob:
                try:
                    parsed = json.loads(raw_blob)
                    ext_status = EngineStatusSnapshot.model_validate(parsed["status"])
                    if ext_status.updated_at > status.updated_at:
                        status = ext_status
                        ext_actions = [
                            LiveActionEvent.model_validate(item)
                            for item in parsed.get("recent_actions", [])
                        ]
                        if ext_actions:
                            actions = ext_actions
                except Exception:
                    pass
        return status, actions

    @api.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @api.get("/api/dashboard", response_model=DashboardPayload)
    def get_dashboard(
        limit: int = Query(default=200, ge=1, le=500),
    ) -> DashboardPayload:
        status, actions = _effective_status_and_actions()
        apps, total = repo.list_applications_filtered(limit=limit, offset=0)
        stats = DashboardStats(**repo.get_application_stats())
        return DashboardPayload(
            status=status,
            stats=stats,
            recent_actions=actions,
            applications=[serialize_application(a) for a in apps],
            total_applications=total,
        )

    @api.get("/api/applications")
    def list_applications(
        status: str | None = Query(default=None),
        search: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        status_enum = _parse_status_filter(status)
        apps, total = repo.list_applications_filtered(
            status=status_enum,
            search=search,
            limit=limit,
            offset=offset,
        )
        return {
            "total": total,
            "items": [serialize_application(a).model_dump(mode="json") for a in apps],
        }

    @api.get("/api/applications/{application_id}", response_model=ApplicationOut)
    def get_application(application_id: str) -> ApplicationOut:
        app = repo.get_application_by_app_id(application_id)
        if app is None:
            raise HTTPException(status_code=404, detail="Application not found")
        return serialize_application(app)

    @api.get("/api/events")
    async def stream_events(request: Request) -> StreamingResponse:
        async def event_generator() -> AsyncIterator[str]:
            status, actions = _effective_status_and_actions()
            apps, total = repo.list_applications_filtered(limit=200, offset=0)
            stats = DashboardStats(**repo.get_application_stats())
            initial = DashboardPayload(
                status=status,
                stats=stats,
                recent_actions=actions,
                applications=[serialize_application(a) for a in apps],
                total_applications=total,
            )
            yield _format_sse("snapshot", initial.model_dump(mode="json"))

            async for msg in _iter_events_with_heartbeat(request, telemetry, repo):
                yield msg

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    async def _iter_events_with_heartbeat(
        request: Request, hub: TelemetryHub, db_repo: Repository
    ) -> AsyncIterator[str]:
        sub = hub.subscribe()
        next_task = asyncio.create_task(sub.__anext__())
        last_seen_db_ts = ""
        try:
            while not hub.is_closed:
                if await request.is_disconnected():
                    break
                done, _ = await asyncio.wait({next_task}, timeout=5.0)
                if next_task in done:
                    try:
                        payload = next_task.result()
                    except StopAsyncIteration:
                        break
                    yield _format_sse(payload["event"], payload["data"])
                    next_task = asyncio.create_task(sub.__anext__())
                else:
                    if hub.is_closed or await request.is_disconnected():
                        break
                    # Periodic heartbeat + external CLI DB sync check
                    yield _format_sse("ping", {"ts": asyncio.get_running_loop().time()})
                    if not hub.status.is_running:
                        raw_blob = db_repo.get_state(RUNTIME_STATE_KEY) or ""
                        if raw_blob and raw_blob != last_seen_db_ts:
                            last_seen_db_ts = raw_blob
                            try:
                                parsed = json.loads(raw_blob)
                                yield _format_sse("status", parsed["status"])
                            except Exception:
                                pass
        finally:
            if not next_task.done():
                next_task.cancel()
                with contextlib.suppress(BaseException):
                    await next_task
            with contextlib.suppress(BaseException):
                await sub.aclose()  # type: ignore[attr-defined]

    dist_dir = frontend_dist_dir or DEFAULT_FRONTEND_DIST
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            api.mount("/assets", StaticFiles(directory=assets_dir), name="frontend-assets")

        @api.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            candidate = (dist_dir / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(dist_dir.resolve()):
                return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")

    return api
