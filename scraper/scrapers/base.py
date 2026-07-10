"""Base class for site scrapers.

A scraper turns a site into :class:`Series` records (``discover``) and can
optionally fill in extra fields from a detail page (``enrich``). Fetching,
proxies, anti-bot, rate limiting, dedupe and export are handled by the
framework and reach the scraper through the injected ``fetcher``.
"""

from __future__ import annotations

import abc
from typing import AsyncIterator, Optional

from ..core.fetcher import Fetcher
from ..core.models import Series


class BaseScraper(abc.ABC):
    #: unique registry name (set by @register)
    name: str = "base"
    #: site root, used for robots.txt and relative-URL resolution
    base_url: str = ""

    async def setup(self, fetcher: Fetcher) -> None:
        """Hook run once before discovery (e.g. load robots.txt)."""
        if self.base_url:
            await fetcher.load_robots(self.base_url)

    @abc.abstractmethod
    def discover(
        self, fetcher: Fetcher, *, limit: Optional[int] = None
    ) -> AsyncIterator[Series]:
        """Yield every discoverable public series.

        Implemented as an async generator so huge catalogues stream through
        the dedupe pipeline without being held in memory all at once. Each
        yielded :class:`Series` should carry whatever fields are cheaply
        available at discovery time (at minimum ``series_id``, ``title``,
        ``url``).
        """
        raise NotImplementedError
        yield  # pragma: no cover  (marks this as an async generator)

    async def enrich(self, fetcher: Fetcher, series: Series) -> bool:
        """Optionally fill in extra fields for one series (in place).

        Returns True if the record was enriched. Default: no-op. Kept
        separate from ``discover`` because enrichment is per-record and
        typically far more expensive (one request each).
        """
        return False
