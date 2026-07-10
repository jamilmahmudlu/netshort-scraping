"""Orchestration: wire a scraper to the fetcher and pipelines.

This is the site-agnostic "engine loop":

    discover  ->  de-duplicate  ->  (optional) enrich  ->  export CSV

It is identical for every scraper; only the injected ``scraper`` differs.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Optional

from ..pipelines.dedupe import Deduplicator
from ..utils.logging import get_logger
from .config import Settings
from .fetcher import Fetcher
from .models import Series

log = get_logger("runner")


@dataclass
class RunStats:
    discovered: int = 0
    duplicates: int = 0
    enriched: int = 0
    enrich_attempted: int = 0
    elapsed: float = 0.0
    series: list[Series] = field(default_factory=list)


async def run(
    scraper,
    settings: Settings,
    *,
    discover_limit: Optional[int] = None,
    enrich_limit: Optional[int] = None,
) -> RunStats:
    started = time.monotonic()
    fetcher = Fetcher(settings)
    dedup = Deduplicator()
    stats = RunStats()

    try:
        await scraper.setup(fetcher)

        # 1) discover + dedupe (streaming), with optional locale filter
        langs = set(settings.languages)
        async for s in scraper.discover(fetcher, limit=discover_limit):
            if langs and s.language and s.language not in langs:
                continue
            if dedup.is_new(s):
                stats.series.append(s)
        stats.discovered = len(stats.series)
        stats.duplicates = dedup.duplicates
        log.info("discovery done: %d unique series (%d dupes filtered)",
                 stats.discovered, stats.duplicates)

        # 2) enrich (bounded)
        n = enrich_limit if enrich_limit is not None else settings.enrich_limit
        targets = stats.series if n == -1 else stats.series[: max(0, n)]
        if targets:
            stats.enrich_attempted = len(targets)
            log.info("enriching %d series (episodes/status/labels/ranking)...",
                     len(targets))
            stats.enriched = await _enrich_all(scraper, fetcher, targets)
            log.info("enrichment done: %d/%d succeeded",
                     stats.enriched, stats.enrich_attempted)
    finally:
        await fetcher.aclose()

    stats.elapsed = time.monotonic() - started
    return stats


async def _enrich_all(scraper, fetcher: Fetcher, targets: list[Series]) -> int:
    """Enrich in batches; the fetcher's own limiter caps real concurrency."""
    done = 0
    ok = 0
    batch = max(8, fetcher.settings.concurrency * 4)
    for i in range(0, len(targets), batch):
        chunk = targets[i : i + batch]
        results = await asyncio.gather(
            *(scraper.enrich(fetcher, s) for s in chunk),
            return_exceptions=True,
        )
        for r in results:
            if r is True:
                ok += 1
        done += len(chunk)
        log.info("  enriched %d/%d (%d ok)", done, len(targets), ok)
    return ok
