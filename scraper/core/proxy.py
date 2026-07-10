"""Proxy pool with rotation, health tracking and automatic cool-down.

Every outbound request asks the pool for an endpoint. The pool counts
failures per endpoint and benches ones that get blocked, bringing them
back after a cooldown. With no proxies configured it returns ``None`` and
requests go out directly.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ProxyEndpoint:
    url: str
    failures: int = 0
    successes: int = 0
    in_flight: int = 0
    cooldown_until: float = 0.0

    @property
    def available(self) -> bool:
        return time.monotonic() >= self.cooldown_until


class ProxyPool:
    """Holds the configured proxy endpoints and hands them out.

    Rotation strategies:
      * ``round_robin`` - cycle in order (spreads load evenly)
      * ``random``      - pick a random healthy endpoint
      * ``least_used``  - pick the endpoint with the fewest in-flight requests
    """

    def __init__(
        self,
        proxies: list[str],
        *,
        rotation: str = "round_robin",
        max_failures: int = 3,
        cooldown: float = 60.0,
    ) -> None:
        self._endpoints = [ProxyEndpoint(url=u) for u in proxies]
        self._rotation = rotation
        self._max_failures = max_failures
        self._cooldown = cooldown
        self._rr_index = 0

    @property
    def enabled(self) -> bool:
        return bool(self._endpoints)

    def _healthy(self) -> list[ProxyEndpoint]:
        return [e for e in self._endpoints if e.available]

    def acquire(self) -> Optional[ProxyEndpoint]:
        """Return a proxy to use, or ``None`` for a direct connection."""
        if not self._endpoints:
            return None
        healthy = self._healthy()
        if not healthy:
            # Everything is on cooldown - take the one that recovers soonest
            # rather than stall the crawl entirely.
            ep = min(self._endpoints, key=lambda e: e.cooldown_until)
        elif self._rotation == "random":
            ep = random.choice(healthy)
        elif self._rotation == "least_used":
            ep = min(healthy, key=lambda e: e.in_flight)
        else:  # round_robin
            self._rr_index = (self._rr_index + 1) % len(healthy)
            ep = healthy[self._rr_index]
        ep.in_flight += 1
        return ep

    def report_success(self, ep: Optional[ProxyEndpoint]) -> None:
        if ep is None:
            return
        ep.in_flight = max(0, ep.in_flight - 1)
        ep.successes += 1
        ep.failures = 0  # reset the streak

    def report_failure(self, ep: Optional[ProxyEndpoint], *, ban: bool = False) -> None:
        """Record a failure. ``ban=True`` (a block/429) benches immediately."""
        if ep is None:
            return
        ep.in_flight = max(0, ep.in_flight - 1)
        ep.failures += 1
        if ban or ep.failures >= self._max_failures:
            ep.cooldown_until = time.monotonic() + self._cooldown

    def stats(self) -> dict:
        return {
            "total": len(self._endpoints),
            "healthy": len(self._healthy()),
            "benched": len(self._endpoints) - len(self._healthy()),
        }
