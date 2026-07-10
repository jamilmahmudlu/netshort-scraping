"""NetShort.com scraper.

Discovery strategy (chosen after inspecting the live site):

* NetShort is a Next.js/Cloudflare site with a client-side-only "load more"
  backed by an internal API that robots.txt disallows (``/prod-web-api*``).
  We therefore do NOT touch that API.
* robots.txt instead advertises a sitemap index of 91 child sitemaps that
  between them list every public series URL - this is the intended, allowed
  discovery path and gives complete coverage in ~92 requests.
* Each sitemap ``<url>`` already carries the series title, cover image,
  description and tags inside its ``<video:video>`` block, so the four
  mandatory fields (+ tags/genre) come straight from discovery.
* Episode count, curated genre labels and popularity ("ranking") are only
  on the public detail page, so they are filled by the optional per-series
  ``enrich`` pass (which parses the page's Next.js RSC payload).

Nothing here knows about proxies, retries or anti-bot handling - that all
lives in the framework and is injected via ``fetcher``.
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
from typing import AsyncIterator, Iterator, Optional

from ..core.exceptions import CaptchaError, FetchError, RestrictedError
from ..core.fetcher import Fetcher
from ..core.models import Series
from ..core.registry import register
from ..utils.logging import get_logger
from ..utils.nextjs import decode_flight, find_object
from .base import BaseScraper

log = get_logger("netshort")

# Trailing id in a series URL, optionally followed by an -ep-N episode suffix.
_SERIES_ID_RE = re.compile(r"-(\d{8,})(?:-ep-\d+)?/?$")
_EPISODE_SUFFIX_RE = re.compile(r"-ep-\d+/?$")
# NetShort publishes the same catalogue under many locale prefixes
# (/zh/episode/..., /ja/episode/...). No prefix == the default English locale.
_LOCALE_RE = re.compile(r"^https?://[^/]+/([a-z]{2})/episode/")

# Tags that are audience/age ratings rather than genres - excluded when
# guessing a primary genre from sitemap tags.
_AGE_RATINGS = frozenset(
    {"all ages", "kids", "teen", "teens", "young adult", "mature", "adult",
     "adults", "everyone", "general"}
)


@register("netshort")
class NetShortScraper(BaseScraper):
    base_url = "https://netshort.com"
    sitemap_index = "https://netshort.com/sitemap_netshortcom.xml"
    # Every shortPlay object in the RSC payload starts with one of these.
    _object_markers = ('{"shortPlayId"', '{"shortPlayLibraryId"')

    # ------------------------------------------------------------------ #
    # discovery
    # ------------------------------------------------------------------ #
    async def discover(
        self, fetcher: Fetcher, *, limit: Optional[int] = None
    ) -> AsyncIterator[Series]:
        children = await self._sitemap_children(fetcher)
        log.info("discovered %d child sitemaps", len(children))

        seen: set[str] = set()
        emitted = 0
        for i, child_url in enumerate(children, 1):
            try:
                resp = await fetcher.get(child_url, expect_html=False)
            except (RestrictedError, CaptchaError) as exc:
                log.warning("skipping sitemap %s: %s", child_url, exc)
                continue
            except FetchError as exc:
                log.error("failed sitemap %s: %s", child_url, exc)
                continue

            new_here = 0
            for rec in self._iter_sitemap_urls(resp.text):
                url = rec["loc"]
                # Keep only canonical series pages: /episode/<slug>-<id>
                # (skip per-episode "-ep-N" URLs and any non-episode paths).
                if not url or "/episode/" not in url or _EPISODE_SUFFIX_RE.search(url):
                    continue
                sid = self._series_id(url)
                if not sid or sid in seen:
                    continue
                seen.add(sid)
                new_here += 1
                emitted += 1
                yield self._series_from_sitemap(sid, rec)
                if limit and emitted >= limit:
                    log.info("reached discovery limit=%d", limit)
                    return
            log.info(
                "sitemap %d/%d %s -> +%d series (total %d)",
                i, len(children), child_url.rsplit("/", 1)[-1], new_here, emitted,
            )

    async def _sitemap_children(self, fetcher: Fetcher) -> list[str]:
        """Return the child sitemap URLs from the sitemap index."""
        # Prefer sitemaps advertised in robots.txt; fall back to the known one.
        index_urls = list(getattr(fetcher, "_robots").sitemaps) or [self.sitemap_index]
        children: list[str] = []
        for idx in index_urls:
            resp = await fetcher.get(idx, expect_html=False)
            children.extend(re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", resp.text))
        # keep only the per-series sitemaps, de-duplicated, in order
        out, seen = [], set()
        for c in children:
            if c not in seen and "site_play" in c:
                seen.add(c)
                out.append(c)
        return out or children

    @staticmethod
    def _series_id(url: str) -> Optional[str]:
        m = _SERIES_ID_RE.search(url)
        return m.group(1) if m else None

    def _series_from_sitemap(self, sid: str, rec: dict) -> Series:
        tags = rec["tags"]
        return Series(
            series_id=sid,
            title=(rec["title"] or "").strip(),
            url=rec["loc"],
            cover_image_url=(rec["thumbnail"] or "").strip(),
            description=(rec["description"] or "").strip(),
            genre=self._primary_genre(tags),
            tags=" | ".join(tags),
            language=self._language(rec["loc"]),
            source=self.name,
        )

    @staticmethod
    def _language(url: str) -> str:
        m = _LOCALE_RE.match(url)
        return m.group(1) if m else "en"

    @staticmethod
    def _primary_genre(tags: list[str]) -> str:
        for t in tags:
            if t.strip().lower() not in _AGE_RATINGS:
                return t.strip()
        return ""

    @staticmethod
    def _iter_sitemap_urls(xml_text: str) -> Iterator[dict]:
        """Stream ``<url>`` records out of a (large) sitemap, flat memory."""
        def local(tag: str) -> str:
            return tag.rsplit("}", 1)[-1]

        ctx = ET.iterparse(io.StringIO(xml_text), events=("start", "end"))
        try:
            _, root = next(ctx)
        except StopIteration:
            return
        for event, elem in ctx:
            if event != "end" or local(elem.tag) != "url":
                continue
            rec = {"loc": None, "title": None, "thumbnail": None,
                   "description": None, "tags": []}
            for child in elem:
                lt = local(child.tag)
                if lt == "loc":
                    rec["loc"] = (child.text or "").strip()
                elif lt == "video":  # the <video:video> wrapper
                    for vc in child:
                        vt = local(vc.tag)
                        txt = (vc.text or "").strip()
                        if vt == "title":
                            rec["title"] = txt
                        elif vt == "thumbnail_loc":
                            rec["thumbnail"] = txt
                        elif vt == "description":
                            rec["description"] = txt
                        elif vt == "tag" and txt:
                            rec["tags"].append(txt)
            if rec["loc"]:
                yield rec
            root.clear()  # release processed <url> elements

    # ------------------------------------------------------------------ #
    # enrichment (optional, one request per series)
    # ------------------------------------------------------------------ #
    async def enrich(self, fetcher: Fetcher, series: Series) -> bool:
        try:
            resp = await fetcher.get(series.url, expect_html=True)
        except (RestrictedError, CaptchaError) as exc:
            log.debug("skip enrich (restricted) %s: %s", series.url, exc)
            return False
        except FetchError as exc:
            log.debug("skip enrich (failed) %s: %s", series.url, exc)
            return False

        blob = decode_flight(resp.text)
        needle = f'"shortPlayId":"{series.series_id}"'
        obj = None
        for marker in self._object_markers:
            candidate = find_object(blob, needle, marker)
            if candidate and str(candidate.get("shortPlayId")) == series.series_id:
                obj = candidate
                break
        if obj is None:
            return False

        # episode count = full episode list length (includes locked episodes)
        vei = obj.get("videoEpisodeInfos")
        if isinstance(vei, list) and vei:
            series.number_of_episodes = len(vei)

        # curated genre/category labels (cleaner than the sitemap tag soup)
        labels = obj.get("shortPlayLabels")
        if isinstance(labels, dict) and labels:
            series.genre = " | ".join(labels.keys())
            if not series.tags:
                series.tags = " | ".join(labels.keys())

        # status: NetShort exposes availability (delisted) but not a clean
        # ongoing/completed flag publicly.
        if obj.get("isDelisted") is True:
            series.status = "Delisted"
        elif series.number_of_episodes:
            series.status = "Available"

        # ranking / popularity signals
        chase, likes = obj.get("totalChaseNums"), obj.get("totalLikeNums")
        parts = []
        if chase:
            parts.append(f"{chase} chasing")
        if likes:
            parts.append(f"{likes} likes")
        if parts:
            series.ranking = ", ".join(parts)

        # fall back to the full intro if the sitemap description was empty
        if not series.description and obj.get("shotIntroduce"):
            series.description = str(obj["shotIntroduce"]).strip()

        series.enriched = True
        return True
