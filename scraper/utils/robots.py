"""robots.txt awareness.

Respecting robots.txt is part of scraping responsibly *and* is exactly how
this site tells us where the data is: NetShort disallows a handful of paths
(and specific bot user-agents) but explicitly advertises its sitemaps and
leaves the public catalogue open. We honour the disallow list and the
advertised ``Crawl-delay``.
"""

from __future__ import annotations

from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from .logging import get_logger

log = get_logger("robots")


class RobotsPolicy:
    def __init__(self, content: str | None, *, ua: str = "*") -> None:
        self._ua = ua
        self._rp: RobotFileParser | None = None
        self._sitemaps: list[str] = []
        self._advertised_delay: float | None = None
        if content:
            self._parse(content)

    def _parse(self, content: str) -> None:
        rp = RobotFileParser()
        rp.parse(content.splitlines())
        self._rp = rp
        # RobotFileParser.site_maps() is a *method* returning a list or None.
        try:
            self._sitemaps = list(rp.site_maps() or [])
        except Exception:
            self._sitemaps = []
        try:
            delay = rp.crawl_delay(self._ua)
            self._advertised_delay = float(delay) if delay is not None else None
        except Exception:
            self._advertised_delay = None

    @property
    def sitemaps(self) -> list[str]:
        return self._sitemaps

    @property
    def advertised_delay(self) -> float | None:
        return self._advertised_delay

    def allowed(self, url: str) -> bool:
        if self._rp is None:
            return True
        try:
            return self._rp.can_fetch(self._ua, url)
        except Exception:
            return True

    @classmethod
    def permissive(cls) -> "RobotsPolicy":
        return cls(None)
