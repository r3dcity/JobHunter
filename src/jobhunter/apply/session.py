"""Persistent Playwright browser session manager with LinkedIn login health check."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

logger = logging.getLogger(__name__)


class BrowserSessionManager:
    """Manages a persistent Chromium context so LinkedIn auth cookies survive across runs."""

    def __init__(self, user_data_dir: Path, headless: bool = False) -> None:
        self.user_data_dir = user_data_dir
        self.headless = headless
        self._pw: Playwright | None = None
        self._context: BrowserContext | None = None

    async def __aenter__(self) -> BrowserSessionManager:
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self._pw = await async_playwright().start()
        self._context = await self._pw.chromium.launch_persistent_context(
            user_data_dir=str(self.user_data_dir),
            headless=self.headless,
            viewport={"width": 1366, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._context is not None:
            await self._context.close()
        if self._pw is not None:
            await self._pw.stop()

    @property
    def context(self) -> BrowserContext:
        if self._context is None:
            raise RuntimeError("BrowserSessionManager must be entered via 'async with'.")
        return self._context

    async def new_page(self) -> Page:
        return await self.context.new_page()

    async def verify_linkedin_logged_in(self, page: Page) -> bool:
        """Return True if the persistent session is authenticated on LinkedIn."""
        await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=30000)
        url = page.url.lower()
        if any(marker in url for marker in ("/login", "/checkpoint", "/uas/login", "authwall")):
            logger.warning("LinkedIn session requires manual login or verification (%s).", page.url)
            return False
        return True
