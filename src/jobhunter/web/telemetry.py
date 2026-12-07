"""In-memory + SQLite-persisted telemetry hub with SSE pub/sub."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from typing import Any

from jobhunter.db.models import Application
from jobhunter.db.repository import Repository
from jobhunter.web.schemas import (
    ActionLevel,
    ApplicationOut,
    CountdownKind,
    CountdownState,
    CurrentJobInfo,
    DashboardStats,
    EnginePhase,
    EngineStatusSnapshot,
    LiveActionEvent,
)

logger = logging.getLogger(__name__)

RUNTIME_STATE_KEY = "live_runtime_snapshot"


def serialize_application(app: Application) -> ApplicationOut:
    """Convert an ORM Application row into a JSON-serializable schema."""
    return ApplicationOut(
        id=app.id,
        application_id=app.application_id,
        linkedin_job_id=app.linkedin_job_id,
        source=app.source or "linkedin",
        required_yoe_min=app.required_yoe_min,
        required_yoe_max=app.required_yoe_max,
        company=app.company,
        role_title=app.role_title,
        location=app.location,
        platform=app.platform,
        job_url=app.job_url,
        external_url=app.external_url,
        fit_score=app.fit_score,
        fit_reasoning=app.fit_reasoning,
        status=app.status.value,
        applied_at=app.applied_at,
        tailored_cv_drive_url=app.tailored_cv_drive_url,
        last_email_at=app.last_email_at,
        last_email_summary=app.last_email_summary,
        gmail_thread_url=app.gmail_thread_url,
        notes=app.notes,
        created_at=app.created_at,
        updated_at=app.updated_at,
    )


class TelemetryHub:
    """Thread-safe event hub that broadcasts live JobHunter status, actions, and job updates."""

    def __init__(
        self,
        *,
        repo: Repository | None = None,
        dry_run: bool = True,
        adapt_cv: bool = True,
        daily_cap: int = 15,
        max_actions: int = 150,
    ) -> None:
        self._repo = repo
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any] | None]] = set()
        self._closed = False
        self._actions: deque[LiveActionEvent] = deque(maxlen=max_actions)
        self._action_seq = 0
        now = datetime.now(timezone.utc)
        applied_today = repo.count_applications_today() if repo is not None else 0
        self._status = EngineStatusSnapshot(
            phase="idle",
            is_running=False,
            dry_run=dry_run,
            adapt_cv=adapt_cv,
            daily_cap=daily_cap,
            applied_today=applied_today,
            updated_at=now,
        )

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def status(self) -> EngineStatusSnapshot:
        return self._status

    def recent_actions(self) -> list[LiveActionEvent]:
        return list(self._actions)

    def get_stats(self) -> DashboardStats:
        if self._repo is None:
            return DashboardStats()
        raw = self._repo.get_application_stats()
        return DashboardStats(**raw)

    def _broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        payload = {"event": event_type, "data": data}
        if not self._subscribers:
            return
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if running_loop is not None and (self._loop is None or running_loop is self._loop):
            self._enqueue_all(payload)
        elif self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._enqueue_all, payload)

    def _enqueue_all(self, payload: dict[str, Any] | None) -> None:
        dead: list[asyncio.Queue[dict[str, Any] | None]] = []
        for queue in self._subscribers:
            try:
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(payload)
            except Exception:
                dead.append(queue)
        for queue in dead:
            self._subscribers.discard(queue)

    @property
    def is_closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        """Signal all SSE subscribers to exit immediately on server shutdown."""
        self._closed = True
        if not self._subscribers:
            return
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if running_loop is not None and (self._loop is None or running_loop is self._loop):
            self._enqueue_all(None)
        elif self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._enqueue_all, None)

    def _persist_snapshot(self) -> None:
        if self._repo is None:
            return
        try:
            blob = json.dumps(
                {
                    "status": self._status.model_dump(mode="json"),
                    "recent_actions": [a.model_dump(mode="json") for a in list(self._actions)[:30]],
                }
            )
            self._repo.set_state(RUNTIME_STATE_KEY, blob)
        except Exception as exc:
            logger.debug("Failed to persist telemetry snapshot: %s", exc)

    def set_phase(
        self,
        phase: EnginePhase,
        current_action: str,
        *,
        is_running: bool | None = None,
        current_profile: str | None = None,
        current_job: CurrentJobInfo | None = None,
        clear_job: bool = False,
        applied_today: int | None = None,
        last_error: str | None = None,
        persist: bool = True,
    ) -> EngineStatusSnapshot:
        updates: dict[str, Any] = {
            "phase": phase,
            "current_action": current_action,
            "updated_at": datetime.now(timezone.utc),
        }
        if is_running is not None:
            updates["is_running"] = is_running
        if current_profile is not None:
            updates["current_profile"] = current_profile
        if clear_job:
            updates["current_job"] = None
        elif current_job is not None:
            updates["current_job"] = current_job
        if applied_today is not None:
            updates["applied_today"] = applied_today
        elif self._repo is not None:
            updates["applied_today"] = self._repo.count_applications_today()
        if last_error is not None:
            updates["last_error"] = last_error

        self._status = self._status.model_copy(update=updates)
        if persist:
            self._persist_snapshot()
        self._broadcast("status", self._status.model_dump(mode="json"))
        return self._status

    def set_countdown(
        self,
        kind: CountdownKind,
        label: str,
        seconds: float,
        *,
        target_at: datetime | None = None,
    ) -> EngineStatusSnapshot:
        total = max(0, int(round(seconds)))
        target = target_at or (
            datetime.now(timezone.utc) + timedelta(seconds=seconds) if seconds > 0 else None
        )
        countdown = CountdownState(
            kind=kind,
            label=label,
            target_at=target,
            total_seconds=total,
        )
        self._status = self._status.model_copy(
            update={"countdown": countdown, "updated_at": datetime.now(timezone.utc)}
        )
        self._persist_snapshot()
        self._broadcast("status", self._status.model_dump(mode="json"))
        return self._status

    def clear_countdown(self) -> EngineStatusSnapshot:
        self._status = self._status.model_copy(
            update={"countdown": CountdownState(), "updated_at": datetime.now(timezone.utc)}
        )
        self._persist_snapshot()
        self._broadcast("status", self._status.model_dump(mode="json"))
        return self._status

    def set_schedule_times(
        self,
        *,
        next_apply_at: datetime | None = None,
        next_gmail_poll_at: datetime | None = None,
    ) -> EngineStatusSnapshot:
        updates: dict[str, Any] = {"updated_at": datetime.now(timezone.utc)}
        if next_apply_at is not None:
            updates["next_apply_at"] = next_apply_at
        if next_gmail_poll_at is not None:
            updates["next_gmail_poll_at"] = next_gmail_poll_at
        self._status = self._status.model_copy(update=updates)
        self._persist_snapshot()
        self._broadcast("status", self._status.model_dump(mode="json"))
        return self._status

    def emit_action(
        self,
        message: str,
        *,
        level: ActionLevel = "info",
        phase: EnginePhase | None = None,
        company: str = "",
        role_title: str = "",
        linkedin_job_id: str = "",
        application_id: str = "",
    ) -> LiveActionEvent:
        self._action_seq += 1
        event = LiveActionEvent(
            id=self._action_seq,
            timestamp=datetime.now(timezone.utc),
            level=level,
            phase=phase or self._status.phase,
            message=message,
            company=company,
            role_title=role_title,
            linkedin_job_id=linkedin_job_id,
            application_id=application_id,
        )
        self._actions.appendleft(event)
        self._broadcast("action", event.model_dump(mode="json"))
        return event

    def publish_application(self, app: Application) -> None:
        item = serialize_application(app)
        self._broadcast("application", item.model_dump(mode="json"))
        if self._repo is not None:
            stats = self.get_stats()
            self._status = self._status.model_copy(
                update={
                    "applied_today": stats.applied_today,
                    "updated_at": datetime.now(timezone.utc),
                }
            )
            self._broadcast("stats", stats.model_dump(mode="json"))
            self._broadcast("status", self._status.model_dump(mode="json"))

    def publish_stats(self) -> None:
        if self._repo is None:
            return
        stats = self.get_stats()
        self._broadcast("stats", stats.model_dump(mode="json"))

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        if self._closed:
            return
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        try:
            while not self._closed:
                item = await queue.get()
                if item is None:
                    break
                yield item
        finally:
            self._subscribers.discard(queue)
