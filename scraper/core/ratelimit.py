"""Async politeness controls: per-host crawl delay + global concurrency.

A single :class:`RateLimiter` enforces both (a) a maximum number of
in-flight requests and (b) a minimum spacing between requests to the same
host (honouring the ``Crawl-delay`` advertised in robots.txt).
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager


class RateLimiter:
    def __init__(self, crawl_delay: float, concurrency: int) -> None:
        self._delay = max(0.0, crawl_delay)
        self._sem = asyncio.Semaphore(max(1, concurrency))
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, host: str) -> asyncio.Lock:
        lock = self._locks.get(host)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[host] = lock
        return lock

    @asynccontextmanager
    async def slot(self, host: str):
        async with self._sem:
            if self._delay > 0:
                loop = asyncio.get_running_loop()
                async with self._lock(host):
                    wait = self._delay - (loop.time() - self._last.get(host, 0.0))
                    if wait > 0:
                        await asyncio.sleep(wait)
                    self._last[host] = loop.time()
            yield
