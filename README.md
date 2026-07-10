# NetShort Series Scraper

A small, **reusable multi-site scraping framework** with its first target
implemented: [netshort.com](https://netshort.com), a short-drama streaming
site. It collects every publicly listed series and writes a clean,
de-duplicated CSV.

The point of the project is not the one CSV - it is an architecture where
**fetching, proxy rotation and anti-bot handling are core, shared services**
and each site is a thin plug-in. Adding a second site means writing one
class, not another script.

---

## What it produces

`output/netshort_series.csv`, one row per series, columns:

| Column | Source | Notes |
|---|---|---|
| `series_id` | URL | numeric id, used as the dedupe key |
| `title` | sitemap | |
| `url` | sitemap | canonical `/episode/<slug>-<id>` page |
| `cover_image_url` | sitemap | |
| `description` | sitemap | |
| `genre` | sitemap tags -> detail labels | curated categories once enriched |
| `number_of_episodes` | detail page | full count incl. locked episodes |
| `status` | detail page | availability (NetShort exposes no clean ongoing/completed flag) |
| `tags` | sitemap | full label set, `\|`-joined |
| `ranking` | detail page | popularity: "N chasing, M likes" |
| `language` | URL | locale of the listing (`en`, `zh`, `ja`, ...) |
| `source` | - | which scraper produced the row |

The delivered `output/netshort_series.csv` has **41,437 series, 0 duplicates**,
across 17 languages (English = 4,434). Core fields are 100% populated; the
detail-only fields are populated for the enriched sample (see below).

The first four (+ tags/genre) are captured for **every** series during
discovery. `number_of_episodes`, `status`, `ranking` and the curated
`genre` come from the per-series detail page and are filled by the optional
**enrichment** pass (see *Reasonable limits* below).

---

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# recommended for real-world anti-bot resistance (TLS impersonation + browser fallback):
pip install -r requirements-optional.txt   # then: playwright install chromium

# full run: discover all series + enrich the first 500 with detail data
python -m scraper netshort --enrich 500

# other examples
python -m scraper netshort --limit 200 --enrich 50     # quick partial run
python -m scraper netshort --enrich 0                  # discovery only (fastest, all series)
python -m scraper netshort --languages en              # English catalogue only (4,434)
python -m scraper netshort --enrich -1                 # enrich EVERYTHING (slow, see below)
python -m scraper --list                               # list registered scrapers
```

Configuration lives in `.env` (copy from `.env.example`) and every value is
also overridable on the CLI (`--proxies`, `--concurrency`, `--crawl-delay`,
`--strategies`, ...).

---

## Write-up

### 1. Which scraping technology / approach, and why

I inspected the live site before choosing anything. NetShort is a
**Next.js (App Router / RSC) site behind Cloudflare**. Two findings drove
the design:

* **The data is in the HTML and the sitemaps, not locked behind a JS-only
  API.** Server-rendered pages embed the full series objects in the Next.js
  Flight payload, and `robots.txt` advertises a sitemap index that lists
  every public series (with title, cover, description and tags inline). So
  the *bulk* of the work needs no browser at all - plain HTTP is faster,
  lighter and cheaper.
* **The realistic blocking risk is Cloudflare's passive TLS/JA3
  fingerprinting**, plus a `robots.txt` that outright bans generic scraper
  user-agents (`Scrapy`, `python-requests`, `wget`, ...).

So the chosen stack is a **layered async HTTP client with TLS impersonation,
and a headless browser only as a fallback**:

* **`curl_cffi` (primary)** - impersonates a real Chrome TLS + HTTP/2
  fingerprint. This is the single highest-ROI anti-bot measure against
  Cloudflare and costs almost nothing per request.
* **`httpx` (fallback)** - universal async HTTP with no native build step;
  used when `curl_cffi` isn't installed or a strategy needs rotating.
* **`playwright` (escalation only)** - full headless Chromium, invoked
  *only* when a request trips a JS challenge. Running 41k pages through a
  browser would be needlessly slow, so it is a targeted fallback, not the
  default.

**Why not Scrapy?** Scrapy is excellent, but here it's the wrong weight: its
Twisted reactor and middleware ceremony are overkill for a site whose data
is a sitemap + server-rendered HTML, its default UA is explicitly banned by
this site's robots.txt, and a bespoke thin framework makes the layered
design (and the proxy and anti-bot seams) explicit and easy
to read. The good ideas from Scrapy - middleware separation, item
pipelines, a spider abstraction - are kept; the runtime baggage is not.

### 2. How the architecture supports new scrapers

Everything hard is site-agnostic and lives in `scraper/core` +
`scraper/pipelines`. A site is a subclass of `BaseScraper` with two methods:

```python
@register("mysite")
class MySiteScraper(BaseScraper):
    base_url = "https://mysite.com"

    async def discover(self, fetcher, *, limit=None):
        # yield Series(...) - use fetcher.get(url); nothing else to wire up
        ...

    async def enrich(self, fetcher, series) -> bool:
        # optional: add extra fields from a detail page
        ...
```

`fetcher.get(url)` already applies proxy rotation, fingerprinting, rate
limiting, anti-bot classification, retries and strategy escalation. The
runner (`discover -> dedupe -> enrich -> CSV`) is identical for every site, and
the CSV schema is the shared `Series` model. Reusable Next.js RSC parsing
lives in `scraper/utils/nextjs.py`, so the *next* Next.js site reuses it.

### 3. How it handles proxies and anti-bot protection

**Proxies (first-class, `scraper/core/proxy.py`).** A `ProxyPool` is injected
into the fetcher; *every* request draws an endpoint from it. It supports
`round_robin` / `random` / `least_used` rotation, tracks per-endpoint
health, and **benches an endpoint on cool-down after repeated failures or a
ban signal (403/429)**, automatically returning it to service later. With no
proxies configured it degrades to direct connections, so the same code path
works with or without a provider. Configure via `PROXIES=` in `.env`.

**Anti-bot (first-class, `scraper/core/antibot.py` + `fetcher.py`).**
- Outbound: rotated, *coherent* browser header fingerprints (UA +
  matching `sec-ch-ua`/platform/`Accept*`), TLS impersonation via
  `curl_cffi`, per-host crawl-delay and concurrency caps.
- Inbound: every response is **classified** - `OK / BLOCKED / CHALLENGE /
  CAPTCHA / RESTRICTED / EMPTY`. The fetcher then acts on the verdict:
  retry with exponential backoff + jitter and a fresh proxy on a block;
  **escalate to the headless browser** on a JS challenge; and **stop and skip
  (never solve)** on a CAPTCHA or a login/payment wall - exactly the
  detect-and-avoid-restricted-areas behaviour we want.

**Bonus - Cloudflare / CAPTCHA.** Cloudflare's *passive* checks are handled
transparently by the TLS impersonation. A Cloudflare *managed JS challenge*
is handled by escalating to Playwright, which lets the challenge auto-solve
in a real browser. Interactive CAPTCHAs are **detected and skipped by
design**, not bypassed.

### Reasonable limits (coverage vs politeness)

The mandatory requirement - *all public series, de-duplicated* - is met by
discovery from the 27 series sitemaps (~41k series in ~28 requests). The
"if available" fields need one request per series; enriching all ~41k at the
advertised `Crawl-delay: 1` would take 10+ hours, which is **not** a
reasonable limit. So enrichment is **capped and configurable** (`ENRICH_LIMIT`
/ `--enrich`): the delivered CSV has core fields for every series and
detail-derived fields for a representative sample. Set `--enrich -1` for a
full (slow, proxy-recommended) enrichment.

---

## How NetShort was approached (recon -> data sources)

| Need | Where it comes from | Why |
|---|---|---|
| Discover all series | `sitemap_netshortcom.xml` -> 27 `site_play_*.xml` | robots-advertised, complete (~41k), ~28 requests |
| title/cover/description/tags | `<video:video>` block in each sitemap `<url>` | already inline - no detail fetch needed |
| episodes/labels/popularity | `/episode/<slug>-<id>` detail page RSC payload | only place these appear publicly |
| *(avoided)* live "load-more" | internal `/prod-web-api*` | **disallowed by robots.txt** - not used |

Per-episode sitemaps (`site_short_*`) and category/blog sitemaps
(`site_list_*`, `site_blog_*`) carry no new series metadata and are skipped.

**Multi-language catalogue.** NetShort publishes the same dramas under 17
locale prefixes (`/episode/...` = English, `/zh/episode/...`, `/ja/episode/...`, ...),
and each localised listing is a **distinct public series with its own id,
cover and episode set** - the ids do not overlap across locales. Since we want
*all publicly available series*, all 41,437 are included and
each row is tagged with its `language`; de-duplication is by the unique
series id/URL, so there are no duplicate records. Pass `--languages en` (or
any locale list) to restrict the output - e.g. the 4,434-title English
catalogue.

---

## Project structure

```
scraper/
  core/                # site-agnostic engine
    config.py          # settings (env + .env + CLI overrides)
    fetcher.py         # orchestrates proxy + fingerprint + anti-bot + retries
    strategies.py      # curl_cffi / httpx / playwright fetch back-ends
    proxy.py           # rotating proxy pool with health + cooldown
    antibot.py         # response classifier + browser fingerprints
    ratelimit.py       # per-host crawl delay + concurrency
    models.py          # the shared Series record / CSV schema
    registry.py        # scraper registry (@register)
    runner.py          # discover -> dedupe -> enrich -> export loop
  scrapers/
    base.py            # BaseScraper contract
    netshort.py        # the NetShort implementation
  pipelines/
    dedupe.py          # de-duplication (by series_id, title fallback)
    csv_exporter.py    # CSV writer
  utils/
    nextjs.py          # reusable Next.js RSC/Flight parsing
    robots.py          # robots.txt awareness (disallow + crawl-delay)
    logging.py
  cli.py               # command-line interface
tests/                 # offline parser tests on small fixtures
output/                # generated CSV
```

## Tests

```bash
python -m pytest -q        # or: python tests/test_parsing.py
```

The tests exercise sitemap parsing, series-id extraction, dedupe and the
Next.js RSC object extraction on small offline fixtures (no network).

## Ethics & limits

Respects `robots.txt` (honours disallowed paths and the advertised
`Crawl-delay`), scrapes only public catalogue pages, never touches the
disallowed internal API, and detects-and-skips any login/payment/CAPTCHA
rather than bypassing it.
