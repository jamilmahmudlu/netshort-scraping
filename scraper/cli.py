"""Command-line interface.

    python -m scraper netshort                 # full run (sitemap + capped enrich)
    python -m scraper netshort --limit 200     # quick partial run
    python -m scraper netshort --enrich 0      # discovery only, no detail pages
    python -m scraper --list                   # list registered scrapers

Everything configurable via .env is also overridable on the command line.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from . import scrapers  # noqa: F401  registers all scrapers
from .core.config import Settings
from .core.registry import available, get_scraper
from .core.runner import run
from .pipelines.csv_exporter import CsvExporter
from .utils.logging import get_logger, setup_logging


def _split(v):
    return [x.strip() for x in v.split(",") if x.strip()] if v else None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="scraper", description="Reusable multi-site scraper")
    p.add_argument("scraper", nargs="?", default="netshort", help="scraper name")
    p.add_argument("--list", action="store_true", help="list registered scrapers and exit")
    p.add_argument("--output", "-o", help="output CSV path")
    p.add_argument("--limit", type=int, default=None, help="max series to discover")
    p.add_argument("--enrich", type=int, default=None,
                   help="max series to enrich (-1 = all, 0 = none)")
    p.add_argument("--languages",
                   help="comma list of locales to keep, e.g. 'en' (default: all)")
    # engine overrides
    p.add_argument("--proxies", help="comma-separated proxy URLs")
    p.add_argument("--concurrency", type=int)
    p.add_argument("--crawl-delay", type=float, dest="crawl_delay")
    p.add_argument("--strategies", help="comma list: curl_cffi,httpx,playwright")
    p.add_argument("--impersonate")
    p.add_argument("--no-robots", action="store_true", help="ignore robots.txt")
    p.add_argument("--log-level", default="INFO")
    return p


async def _amain(args) -> int:
    setup_logging(args.log_level)
    log = get_logger("cli")

    if args.list:
        print("Registered scrapers:", ", ".join(available()) or "(none)")
        return 0

    try:
        scraper_cls = get_scraper(args.scraper)
    except KeyError as exc:
        log.error(str(exc))
        return 2

    settings = Settings.from_env(
        proxies=_split(args.proxies),
        concurrency=args.concurrency,
        crawl_delay=args.crawl_delay,
        fetch_strategies=_split(args.strategies),
        impersonate=args.impersonate,
        respect_robots=False if args.no_robots else None,
        languages=_split(args.languages),
    )

    scraper = scraper_cls()
    log.info("running scraper '%s'", scraper.name)
    stats = await run(
        scraper, settings,
        discover_limit=args.limit,
        enrich_limit=args.enrich,
    )

    out = args.output or f"{settings.output_dir}/{scraper.name}_series.csv"
    written = CsvExporter(out).export(stats.series)
    log.info(
        "DONE: %d series -> %s | dupes=%d enriched=%d/%d | %.1fs",
        written, out, stats.duplicates, stats.enriched, stats.enrich_attempted,
        stats.elapsed,
    )
    print(f"\nWrote {written} series to {out}")
    return 0


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(_amain(args))
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
