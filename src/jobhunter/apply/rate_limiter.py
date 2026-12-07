"""Humanized pacing, daily application caps, and circuit-breaker guardrails."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import logging
import random

logger = logging.getLogger(__name__)


class RateLimiter:
    def __init__(
        self,
        *,
        daily_cap: int = 15,
        min_action_delay_sec: float = 0.9,
        max_action_delay_sec: float = 2.2,
        min_between_apps_sec: int = 12,
        max_between_apps_sec: int = 25,
    ) -> None:
        self.daily_cap = daily_cap
        self.min_action_delay_sec = min_action_delay_sec
        self.max_action_delay_sec = max_action_delay_sec
        self.min_between_apps_sec = min_between_apps_sec
        self.max_between_apps_sec = max_between_apps_sec
        self.tripped = False
        self.trip_reason = ""

    def can_apply(self, applied_today: int) -> bool:
        if self.tripped:
            logger.warning("Circuit breaker tripped: %s", self.trip_reason)
            return False
        if applied_today >= self.daily_cap:
            logger.info("Daily application cap reached (%d/%d).", applied_today, self.daily_cap)
            return False
        return True

    def trip(self, reason: str) -> None:
        self.tripped = True
        self.trip_reason = reason
        logger.error("Tripping rate-limiter circuit breaker: %s", reason)

    async def human_pause(self) -> None:
        lo = min(self.min_action_delay_sec, 1.5)
        hi = min(max(self.max_action_delay_sec, lo + 0.3), 2.8)
        await asyncio.sleep(random.uniform(lo, hi))

    async def step_pause(self) -> None:
        """Short natural pause (~0.6-1.3s) between in-modal wizard steps."""
        await asyncio.sleep(random.uniform(0.6, 1.3))

<<<<<<< Updated upstream
    async def between_applications_pause(self) -> None:
        from jobhunter.dashboard.state import dashboard_state

=======
    async def between_applications_pause(
        self,
        *,
        on_cooldown: Callable[[float, datetime], None] | None = None,
    ) -> None:
>>>>>>> Stashed changes
        delay = random.uniform(self.min_between_apps_sec, self.max_between_apps_sec)
        target_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
        if on_cooldown is not None:
            on_cooldown(delay, target_at)
        logger.info("Cooling down %.0fs before next application...", delay)
        dashboard_state.set_cooldown(delay)
        try:
            await asyncio.sleep(delay)
        finally:
            dashboard_state.set_cooldown(None)
