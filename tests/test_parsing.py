"""Offline tests for the parsing / dedupe / anti-bot logic (no network).

Run with either:  python -m pytest -q   |   python tests/test_parsing.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIX = Path(__file__).resolve().parent / "fixtures"

from scraper.core.antibot import AntiBotDetector, Verdict
from scraper.core.models import Series
from scraper.pipelines.dedupe import Deduplicator
from scraper.scrapers.netshort import NetShortScraper
from scraper.utils.nextjs import decode_flight, find_object


def test_sitemap_parsing_and_series_fields():
    ns = NetShortScraper()
    xml = (FIX / "sample_sitemap.xml").read_text()
    recs = list(ns._iter_sitemap_urls(xml))
    assert len(recs) == 3  # 2 series + 1 episode url

    # the episode-suffix URL must be filtered out at discovery
    series = [
        ns._series_from_sitemap(ns._series_id(r["loc"]), r)
        for r in recs
        if "/episode/" in r["loc"] and not r["loc"].endswith("-ep-2")
    ]
    assert len(series) == 2
    s = series[0]
    assert s.series_id == "1234567890123456"
    assert s.title == "Test Series"
    assert s.cover_image_url == "https://cover.example/abc.webp"
    assert "comma" in s.description
    # "All Ages" is an age-rating, so the primary genre is the next tag
    assert s.genre == "Revenge"
    assert s.tags == "All Ages | Revenge | Modern Romance"


def test_series_id_extraction():
    ns = NetShortScraper()
    assert ns._series_id("https://netshort.com/episode/x-1808055875428081665") == "1808055875428081665"
    assert ns._series_id("https://netshort.com/episode/x-1808055875428081665-ep-5") == "1808055875428081665"
    assert ns._series_id("https://netshort.com/drama/Karma-123") is None  # too short / not episode


def test_dedupe():
    d = Deduplicator()
    a = Series(series_id="1", title="A", url="u1")
    b = Series(series_id="1", title="A dup", url="u1")
    c = Series(series_id="2", title="B", url="u2")
    assert d.is_new(a) is True
    assert d.is_new(b) is False   # same id
    assert d.is_new(c) is True
    assert d.duplicates == 1


def test_nextjs_object_extraction():
    html = (FIX / "sample_detail.html").read_text()
    blob = decode_flight(html)
    obj = find_object(blob, '"shortPlayId":"1234567890123456"', '{"shortPlayId"')
    assert obj is not None
    assert obj["shortPlayName"] == "Test Series"
    assert len(obj["videoEpisodeInfos"]) == 3          # incl. locked
    assert list(obj["shortPlayLabels"].keys()) == ["Revenge", "Modern Romance"]
    assert obj["isDelisted"] is False


def test_antibot_classification():
    det = AntiBotDetector()
    assert det.classify(200, {}, "<html>" + "x" * 500 + "</html>").verdict is Verdict.OK
    assert det.classify(429, {}, "slow down").verdict is Verdict.BLOCKED
    assert det.classify(403, {}, "forbidden").verdict is Verdict.BLOCKED
    assert det.classify(200, {"cf-mitigated": "challenge"}, "just a moment").verdict is Verdict.CHALLENGE
    assert det.classify(200, {}, "<div class='cf-turnstile'></div>").verdict is Verdict.CAPTCHA
    # a public page that merely contains "please log in" chrome is NOT restricted
    assert det.classify(200, {}, "<html>" + "please log in" + "y" * 500 + "</html>").verdict is Verdict.OK
    assert det.classify(402, {}, "payment required").verdict is Verdict.RESTRICTED


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"  ok {fn.__name__}")
    print(f"\n{len(fns)} tests passed")


if __name__ == "__main__":
    _run_all()
