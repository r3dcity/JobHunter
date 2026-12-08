"""Async background scheduler runner for JobHunter live dashboard."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta, timezone

from jobhunter.config import Settings
from jobhunter.web.telemetry import TelemetryHub

logger = logging.getLogger(__name__)


class JobHunterRunner:
    """Schedules apply cycles and Gmail polling in the FastAPI asyncio loop."""

    def __init__(
        self,
        *,
        settings: Settings,
        telemetry: TelemetryHub,
        dry_run_override: bool | None = None,
    ) -> None:
        self.settings = settings
        self.telemetry = telemetry
        self.dry_run_override = dry_run_override
        self._apply_lock = asyncio.Lock()
        self._tasks: list[asyncio.Task[None]] = []
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        if self._tasks:
            return
        self._stop_event.clear()
        loop = asyncio.get_running_loop()
        self.telemetry.bind_loop(loop)
        self._tasks = [
            asyncio.create_task(self._apply_loop(), name="jobhunter-apply-loop"),
            asyncio.create_task(self._gmail_loop(), name="jobhunter-gmail-loop"),
        ]

    async def stop(self) -> None:
        self._stop_event.set()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(
                    asyncio.gather(*self._tasks, return_exceptions=True),
                    timeout=3.0,
                )
        self._tasks.clear()

    async def _run_apply_once(self) -> None:
        from jobhunter.main import _run_apply_cycle

        async with self._apply_lock:
            try:
                count = await _run_apply_cycle(
                    self.settings,
                    dry_run_override=self.dry_run_override,
                    telemetry=self.telemetry,
                )
                self.telemetry.emit_action(
                    f"Apply cycle finished ({count} application(s) completed)",
                    level="success" if count > 0 else "info",
                    phase="idle",
                )
                self.telemetry.set_phase(
                    "idle",
                    "Waiting for next scheduled apply cycle",
                    is_running=False,
                    clear_job=True,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Scheduled apply cycle failed: %s", exc)
                self.telemetry.set_phase(
                    "error",
                    f"Apply cycle error: {exc}",
                    is_running=False,
                    clear_job=True,
                    last_error=str(exc),
                )
                self.telemetry.emit_action(
                    f"Apply cycle error: {exc}",
                    level="error",
                    phase="error",
                )

    async def _run_gmail_once(self) -> None:
        from jobhunter.main import _poll_gmail_once

        try:
            self.telemetry.emit_action("Polling Gmail for recruiter & ATS replies", phase="polling_gmail")
            await asyncio.to_thread(_poll_gmail_once, self.settings)
            self.telemetry.publish_stats()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Scheduled Gmail poll failed: %s", exc)
            self.telemetry.emit_action(
                f"Gmail poll warning: {exc}",
                level="warning",
                phase="polling_gmail",
            )

    async def _apply_loop(self) -> None:
        interval_sec = max(60, int(self.settings.apply_interval_minutes * 60))
        while not self._stop_event.is_set():
            await self._run_apply_once()
            if self._stop_event.is_set():
                break
            next_at = datetime.now(timezone.utc) + timedelta(seconds=interval_sec)
            self.telemetry.set_schedule_times(next_apply_at=next_at)
            self.telemetry.set_countdown(
                "next_apply_cycle",
                "Next Scheduled Apply Cycle",
                interval_sec,
                target_at=next_at,
            )
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval_sec)
            except asyncio.TimeoutError:
                continue

    async def _gmail_loop(self) -> None:
        interval_sec = max(60, int(self.settings.gmail_poll_interval_minutes * 60))
        while not self._stop_event.is_set():
            next_poll = datetime.now(timezone.utc) + timedelta(seconds=interval_sec)
            self.telemetry.set_schedule_times(next_gmail_poll_at=next_poll)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval_sec)
                break
            except asyncio.TimeoutError:
                await self._run_gmail_once()
