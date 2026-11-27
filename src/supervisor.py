"""Keeps `firecrawl-local serve` running as a child process and restarts it when a setting changes."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Mapping
from contextlib import suppress

from src.store import ScraperSettings

logger = logging.getLogger(__name__)

STOP_SECONDS = 10.0
RESTART_SECONDS = 3.0


class ScraperSupervisor:
    """`command` starts the scraper on a loopback port; settings become its environment and flags."""

    def __init__(self, command: list[str], base_env: Mapping[str, str] | None = None,
                 restart_seconds: float = RESTART_SECONDS) -> None:
        self._command = command
        self._base_env = dict(os.environ if base_env is None else base_env)
        self._restart_seconds = restart_seconds
        self._lock = asyncio.Lock()
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task | None = None

    def launch(self, settings: ScraperSettings) -> tuple[list[str], dict[str, str]]:
        """(command, environment) for `settings`. Inherited FIRECRAWL_ variables are dropped, so that only the
        saved settings decide what the scraper may do; the Chrome path is not a setting and stays."""
        env = {name: value for name, value in self._base_env.items()
               if not name.startswith("FIRECRAWL_") or name == "FIRECRAWL_CHROME_PATH"}
        env["FIRECRAWL_CLOUD"] = settings.cloud
        if settings.cloud_key:
            env["FIRECRAWL_API_KEY"] = settings.cloud_key
        command = [*self._command, *(["--allow-private"] if settings.allow_private else [])]
        return command, env

    async def apply(self, settings: ScraperSettings) -> None:
        """Stop the running scraper, if any, and start one with `settings`."""
        async with self._lock:
            await self._halt()
            self._stop = asyncio.Event()
            self._task = asyncio.create_task(self._keep_running(*self.launch(settings), self._stop))

    async def stop(self) -> None:
        async with self._lock:
            await self._halt()

    async def _halt(self) -> None:
        if self._task and self._stop:
            self._stop.set()
            await self._task
        self._task = self._stop = None

    async def _keep_running(self, command: list[str], env: dict[str, str], stop: asyncio.Event) -> None:
        stopped = asyncio.create_task(stop.wait())
        try:
            while not stop.is_set():
                try:
                    process = await asyncio.create_subprocess_exec(*command, env=env)
                except OSError:
                    logger.exception("The scraper could not start")
                else:
                    exited = asyncio.create_task(process.wait())
                    await asyncio.wait({exited, stopped}, return_when=asyncio.FIRST_COMPLETED)
                    if stop.is_set():
                        await self._terminate(process, exited)
                        return
                    logger.warning("The scraper exited with code %s; restarting", process.returncode)
                await asyncio.wait({stopped}, timeout=self._restart_seconds)
        finally:
            stopped.cancel()

    @staticmethod
    async def _terminate(process: asyncio.subprocess.Process, exited: asyncio.Task) -> None:
        with suppress(ProcessLookupError):
            process.terminate()
        done, _ = await asyncio.wait({exited}, timeout=STOP_SECONDS)
        if not done:
            with suppress(ProcessLookupError):
                process.kill()
            await exited
