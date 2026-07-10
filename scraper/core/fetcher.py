"""The Fetcher - the orchestration point where anti-bot handling lives.

A single ``Fetcher.get(url)`` call transparently applies, per request:

  * a rotated proxy (from :class:`ProxyPool`)
  * a rotated, coherent browser header fingerprint
  * per-host crawl delay + global concurrency limits
  * response classification (:class:`AntiBotDetector`)
  * retry with exponential backoff + jitter
  * strategy escalation (curl_cffi -> httpx -> headless browser) when a
    request is blocked or hits a JS challenge
  * a hard stop (skip) on CAPTCHA / login / payment

Scrapers never touch any of this; they just ask for URLs.
"""

from __future__ import annotations

import asyncio
import random
from urllib.parse import urljoin, urlparse

from .antibot import AntiBotDetector, FingerprintProvider, Verdict
from .config import Settings
from .exceptions import BlockedError, CaptchaError, FetchError, RestrictedError
from .proxy import ProxyPool
from .ratelimit import RateLimiter
from .strategies import FetchResponse, build_strategies
from ..utils.logging import get_logger
from ..utils.robots import RobotsPolicy

log = get_logger("fetcher")


class Fetcher:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._strategies = build_strategies(
            settings.fetch_strategies, impersonate=settings.impersonate
        )
        self._proxies = ProxyPool(
            settings.proxies,
            rotation=settings.proxy_rotation,
            max_failures=settings.proxy_max_failures,
            cooldown=settings.proxy_cooldown,
        )
        self._detector = AntiBotDetector()
        self._fingerprints = FingerprintProvider(settings.user_agents)
        self._limiter = RateLimiter(settings.crawl_delay, settings.concurrency)
        self._robots = RobotsPolicy.permissive()
        log.info(
            "fetcher ready: strategies=%s proxies=%d concurrency=%d delay=%.1fs",
            [s.name for s in self._strategies],
            len(settings.proxies),
            settings.concurrency,
            settings.crawl_delay,
        )

    # -- strategy selection -------------------------------------------------
    def _browser_strategy(self):
        for s in self._strategies:
            if s.name == "playwright":
                return s
        return None

    def _strategy_for(self, idx: int, want_browser: bool):
        if want_browser:
            b = self._browser_strategy()
            if b is not None:
                return b
        return self._strategies[min(idx, len(self._strategies) - 1)]

    # -- robots -------------------------------------------------------------
    async def load_robots(self, base_url: str) -> RobotsPolicy:
        """Fetch and apply robots.txt (crawl-delay + disallow rules)."""
        if not self.settings.respect_robots:
            return self._robots
        url = urljoin(base_url, "/robots.txt")
        try:
            resp = await self.get(url, expect_html=False, check_robots=False)
            policy = RobotsPolicy(resp.text)
            self._robots = policy
            if policy.advertised_delay and policy.advertised_delay > self._limiter._delay:
                self._limiter._delay = policy.advertised_delay
                log.info("adopting robots Crawl-delay=%.1fs", policy.advertised_delay)
            return policy
        except Exception as exc:  # robots is best-effort
            log.warning("could not load robots.txt: %s", exc)
            return self._robots

    # -- main entry ---------------------------------------------------------
    async def get(
        self,
        url: str,
        *,
        expect_html: bool = True,
        referer: str | None = None,
        check_robots: bool = True,
    ) -> FetchResponse:
        if check_robots and self.settings.respect_robots and not self._robots.allowed(url):
            raise RestrictedError(f"disallowed by robots.txt: {url}")

        host = urlparse(url).netloc
        idx = 0
        want_browser = False
        last_reason = "unknown"

        for attempt in range(self.settings.max_retries + 1):
            proxy = self._proxies.acquire()
            proxy_url = proxy.url if proxy else None
            strategy = self._strategy_for(idx, want_browser)
            headers = self._fingerprints.headers(referer=referer)

            try:
                async with self._limiter.slot(host):
                    resp = await strategy.fetch(
                        url,
                        headers=headers,
                        proxy=proxy_url,
                        timeout=self.settings.timeout,
                    )
            except Exception as exc:
                last_reason = f"{type(exc).__name__}: {exc}"
                self._proxies.report_failure(proxy, ban=False)
                log.debug("attempt %d transport error on %s: %s", attempt, url, last_reason)
                await self._backoff(attempt)
                idx += 1
                continue

            verdict = self._detector.classify(
                resp.status, resp.headers, resp.text, expect_html=expect_html
            )
            last_reason = verdict.reason

            if verdict.ok:
                self._proxies.report_success(proxy)
                return resp

            # Restricted areas we are told not to touch: stop immediately.
            if verdict.should_skip:
                self._proxies.report_success(proxy)  # not the proxy's fault
                if verdict.verdict is Verdict.CAPTCHA:
                    raise CaptchaError(f"captcha at {url}: {verdict.reason}")
                raise RestrictedError(f"restricted at {url}: {verdict.reason}")

            # JS challenge: escalate to a real browser next round.
            if verdict.needs_browser:
                self._proxies.report_failure(proxy, ban=True)
                if self._browser_strategy() is not None:
                    want_browser = True
                    log.info("challenge on %s -> escalating to headless browser", url)
                else:
                    log.warning("challenge on %s but no browser strategy available", url)
                await self._backoff(attempt)
                idx += 1
                continue

            # Hard block / rate-limit / soft-empty: rotate proxy + backoff.
            self._proxies.report_failure(proxy, ban=True)
            log.debug("attempt %d blocked on %s: %s", attempt, url, verdict.reason)
            await self._backoff(attempt)
            idx += 1

        raise BlockedError(f"exhausted retries for {url}: {last_reason}")

    async def _backoff(self, attempt: int) -> None:
        base = self.settings.backoff_base ** attempt
        await asyncio.sleep(base + random.uniform(0, 0.5))

    async def aclose(self) -> None:
        for s in self._strategies:
            try:
                await s.aclose()
            except Exception:
                pass

    # expose stats for logging
    def proxy_stats(self) -> dict:
        return self._proxies.stats()
