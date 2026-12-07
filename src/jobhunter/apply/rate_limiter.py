"""Humanized pacing, daily application caps, and circuit-breaker guardrails."""

from __future__ import annotations

import asyncio
import logging
import random

logger = logging.getLogger(__name__)


class RateLimiter:
    def __init__(
        self,
        *,
        daily_cap: int = 15,
        min_action_delay_sec: float = 3.0,
        max_action_delay_sec: float = 9.0,
        min_between_apps_sec: int = 90,
        max_between_apps_sec: int = 240,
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
        delay = random.uniform(self.min_action_delay_sec, self.max_action_delay_sec)
        await asyncio.sleep(delay)

    async def between_applications_pause(self) -> None:
        delay = random.uniform(self.min_between_apps_sec, self.max_between_apps_sec)
        logger.info("Cooling down %.0fs before next application...", delay)
        await asyncio.sleep(delay)
