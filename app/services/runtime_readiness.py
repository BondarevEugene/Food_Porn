"""Bounded, non-sensitive readiness checks; liveness remains dependency-free."""
from __future__ import annotations

import asyncio
from time import monotonic


class RuntimeReadiness:
    def __init__(self, check_database, *, clock=monotonic, ttl: float = 15, timeout: float = 2):
        self._check = check_database
        self._clock = clock
        self._ttl = ttl
        self._timeout = timeout
        self._lock = asyncio.Lock()
        self._checked_at: float | None = None
        self._database_ok = False

    async def database_ready(self) -> bool:
        # A public probe cannot force a DB connection for every HTTP request.
        async with self._lock:
            now = self._clock()
            if self._checked_at is not None and now - self._checked_at < self._ttl:
                return self._database_ok
            try:
                async with asyncio.timeout(self._timeout):
                    await self._check()
                self._database_ok = True
            except Exception:
                # No database exception, host, credentials or order data is exposed.
                self._database_ok = False
            self._checked_at = self._clock()
            return self._database_ok

    async def ready(self, pipeline, poll_task) -> bool:
        if not pipeline or poll_task is None or poll_task.done():
            return False
        try:
            state = pipeline.diagnostics()
            recovery = pipeline._recovery_task
            if (not state["workers_configured"] or
                    state["workers_running"] != state["workers_configured"] or
                    recovery is None or recovery.done()):
                return False
        except (AttributeError, KeyError, TypeError):
            return False
        return await self.database_ready()
