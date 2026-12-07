"""Thread-safe runtime telemetry, countdown timers, and live log streaming for the web dashboard."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

NOISY_LOGGER_PREFIXES = (
    "httpcore",
    "httpx",
    "googleapiclient.discovery",
    "urllib3",
    "asyncio",
    "apscheduler.executors",
)


@dataclass
class LiveEvent:
    id: int
    timestamp: str
    epoch: float
    level: str
    source: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.timestamp,
            "epoch": self.epoch,
            "level": self.level,
            "source": self.source,
            "message": self.message,
        }


class DashboardRuntimeState:
    """Holds live phase, active job, countdown targets, and recent action logs."""

    def __init__(self, max_events: int = 250) -> None:
        self._lock = threading.RLock()
        self._next_event_id = 1
        self._events: deque[LiveEvent] = deque(maxlen=max_events)

        self.started_at_epoch: float = time.time()
        self.mode: str = "idle"
        self.phase: str = "Idle"
        self.detail: str = "Waiting for next cycle"
        self.current_profile: str = ""
        self.current_job: dict[str, Any] | None = None
        self.job_started_epoch: float | None = None

        # Countdown targets (Unix epoch seconds) + total duration for progress bars
        self.cooldown_until_epoch: float | None = None
        self.cooldown_duration_sec: float = 0.0
        self.next_apply_epoch: float | None = None
        self.apply_interval_sec: float = 1800.0
        self.next_gmail_epoch: float | None = None
        self.gmail_interval_sec: float = 300.0

        # Active config flags
        self.dry_run: bool = True
        self.adapt_cv: bool = True
        self.daily_cap: int = 15
        self.min_fit_score: int = 70
        self.sheet_id: str = ""

        # Optional trigger callbacks wired by daemon / dashboard server
        self._on_trigger_apply: Callable[[], bool] | None = None
        self._on_trigger_gmail: Callable[[], bool] | None = None

    def configure(
        self,
        *,
        mode: str | None = None,
        dry_run: bool | None = None,
        adapt_cv: bool | None = None,
        daily_cap: int | None = None,
        min_fit_score: int | None = None,
        apply_interval_minutes: int | None = None,
        gmail_interval_minutes: int | None = None,
        sheet_id: str | None = None,
    ) -> None:
        with self._lock:
            if mode is not None:
                self.mode = mode
            if dry_run is not None:
                self.dry_run = dry_run
            if adapt_cv is not None:
                self.adapt_cv = adapt_cv
            if daily_cap is not None:
                self.daily_cap = daily_cap
            if min_fit_score is not None:
                self.min_fit_score = min_fit_score
            if apply_interval_minutes is not None:
                self.apply_interval_sec = float(apply_interval_minutes * 60)
            if gmail_interval_minutes is not None:
                self.gmail_interval_sec = float(gmail_interval_minutes * 60)
            if sheet_id is not None:
                self.sheet_id = sheet_id

    def set_triggers(
        self,
        *,
        on_apply: Callable[[], bool] | None = None,
        on_gmail: Callable[[], bool] | None = None,
    ) -> None:
        with self._lock:
            self._on_trigger_apply = on_apply
            self._on_trigger_gmail = on_gmail

    def trigger_apply(self) -> tuple[bool, str]:
        with self._lock:
            cb = self._on_trigger_apply
        if cb is None:
            return False, "Manual trigger is only available in `run-daemon` or `dashboard` mode."
        started = cb()
        if not started:
            return False, "An apply cycle is already running."
        return True, "Apply cycle triggered."

    def trigger_gmail(self) -> tuple[bool, str]:
        with self._lock:
            cb = self._on_trigger_gmail
        if cb is None:
            return False, "Manual trigger is only available in `run-daemon` or `dashboard` mode."
        started = cb()
        if not started:
            return False, "A Gmail poll is already running."
        return True, "Gmail poll triggered."

    def set_phase(
        self,
        phase: str,
        detail: str = "",
        *,
        profile: str | None = None,
        job: dict[str, Any] | None = None,
        clear_job: bool = False,
    ) -> None:
        with self._lock:
            self.phase = phase
            if detail:
                self.detail = detail
            if profile is not None:
                self.current_profile = profile
            if clear_job:
                self.current_job = None
                self.job_started_epoch = None
            elif job is not None:
                prev_id = (self.current_job or {}).get("job_id")
                if job.get("job_id") != prev_id:
                    self.job_started_epoch = time.time()
                self.current_job = dict(job)

    def set_cooldown(self, duration_sec: float | None) -> None:
        with self._lock:
            if duration_sec is None or duration_sec <= 0:
                self.cooldown_until_epoch = None
                self.cooldown_duration_sec = 0.0
            else:
                self.cooldown_duration_sec = float(duration_sec)
                self.cooldown_until_epoch = time.time() + float(duration_sec)
                self.phase = "Cooling Down"
                self.detail = f"Pausing {duration_sec:.0f}s before next job application"

    def set_schedule_targets(
        self,
        *,
        next_apply_epoch: float | None = None,
        next_gmail_epoch: float | None = None,
    ) -> None:
        with self._lock:
            if next_apply_epoch is not None:
                self.next_apply_epoch = next_apply_epoch
            if next_gmail_epoch is not None:
                self.next_gmail_epoch = next_gmail_epoch

    def add_event(self, *, level: str, source: str, message: str) -> None:
        now = time.time()
        ts_str = datetime.fromtimestamp(now, tz=timezone.utc).strftime("%H:%M:%S")
        with self._lock:
            evt = LiveEvent(
                id=self._next_event_id,
                timestamp=ts_str,
                epoch=now,
                level=level.upper(),
                source=source,
                message=message,
            )
            self._next_event_id += 1
            self._events.append(evt)

    def snapshot_runtime(self, since_event_id: int = 0) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        now = time.time()
        with self._lock:
            cooldown_until = self.cooldown_until_epoch
            if cooldown_until is not None and cooldown_until <= now:
                cooldown_until = None

            runtime = {
                "now_epoch": now,
                "uptime_sec": max(0.0, now - self.started_at_epoch),
                "mode": self.mode,
                "phase": self.phase,
                "detail": self.detail,
                "current_profile": self.current_profile,
                "current_job": self.current_job,
                "job_started_epoch": self.job_started_epoch,
                "cooldown_until_epoch": cooldown_until,
                "cooldown_duration_sec": self.cooldown_duration_sec,
                "next_apply_epoch": self.next_apply_epoch,
                "apply_interval_sec": self.apply_interval_sec,
                "next_gmail_epoch": self.next_gmail_epoch,
                "gmail_interval_sec": self.gmail_interval_sec,
                "dry_run": self.dry_run,
                "adapt_cv": self.adapt_cv,
                "daily_cap": self.daily_cap,
                "min_fit_score": self.min_fit_score,
                "sheet_url": (
                    f"https://docs.google.com/spreadsheets/d/{self.sheet_id}"
                    if self.sheet_id
                    else ""
                ),
                "triggers_enabled": self._on_trigger_apply is not None,
            }
            events = [e.to_dict() for e in self._events if e.id > since_event_id]
            return runtime, events


class DashboardLogHandler(logging.Handler):
    """Forwards clean JobHunter log messages into `dashboard_state` for live UI streaming."""

    def __init__(self, state: DashboardRuntimeState) -> None:
        super().__init__(level=logging.INFO)
        self._state = state

    def emit(self, record: logging.LogRecord) -> None:
        name = record.name or "jobhunter"
        if any(name.startswith(prefix) for prefix in NOISY_LOGGER_PREFIXES):
            return
        try:
            msg = record.getMessage().strip()
            if not msg:
                return
            short_src = name.split(".")[-1]
            self._state.add_event(
                level=record.levelname,
                source=short_src,
                message=msg,
            )
        except Exception:
            pass


dashboard_state = DashboardRuntimeState()
