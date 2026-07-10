"""Pluggable fetch back-ends ("strategies").

Each strategy knows how to perform a single HTTP GET and return a uniform
:class:`FetchResponse`. They form an *escalation ladder* configured in
``FETCH_STRATEGIES``:

    curl_cffi  ->  httpx  ->  playwright

* ``curl_cffi``  - impersonates a real Chrome TLS/JA3 + HTTP2 fingerprint.
  Beats Cloudflare's passive fingerprinting cheaply; the default primary.
* ``httpx``      - plain async HTTP. Universal fallback, no native deps.
* ``playwright`` - full headless Chromium. Slow/heavy, used only to pass a
  JS challenge the cheaper strategies tripped on.

All optional back-ends import lazily, so the framework runs with whatever
is installed and reports the rest as unavailable.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Optional

from .proxy import ProxyEndpoint


@dataclass
class FetchResponse:
    status: int
    headers: dict
    text: str
    url: str
    strategy: str


class FetchStrategy(abc.ABC):
    name: str = "base"

    @property
    @abc.abstractmethod
    def available(self) -> bool:
        ...

    @abc.abstractmethod
    async def fetch(
        self,
        url: str,
        *,
        headers: dict,
        proxy: Optional[str],
        timeout: float,
    ) -> FetchResponse:
        ...

    async def aclose(self) -> None:  # pragma: no cover - default no-op
        pass


class HttpxStrategy(FetchStrategy):
    name = "httpx"

    def __init__(self) -> None:
        try:
            import httpx  # noqa: F401
            self._httpx = httpx
        except ImportError:
            self._httpx = None
        self._clients: dict[str, object] = {}  # keyed by proxy ("" = direct)

    @property
    def available(self) -> bool:
        return self._httpx is not None

    def _client(self, proxy: Optional[str], timeout: float):
        key = proxy or ""
        client = self._clients.get(key)
        if client is None:
            client = self._httpx.AsyncClient(
                proxy=proxy,
                timeout=timeout,
                follow_redirects=True,
            )
            self._clients[key] = client
        return client

    async def fetch(self, url, *, headers, proxy, timeout) -> FetchResponse:
        client = self._client(proxy, timeout)
        r = await client.get(url, headers=headers)
        return FetchResponse(
            status=r.status_code,
            headers=dict(r.headers),
            text=r.text,
            url=str(r.url),
            strategy=self.name,
        )

    async def aclose(self) -> None:
        for client in self._clients.values():
            await client.aclose()
        self._clients.clear()


class CurlCffiStrategy(FetchStrategy):
    name = "curl_cffi"

    def __init__(self, impersonate: str = "chrome") -> None:
        self._impersonate = impersonate
        try:
            from curl_cffi import requests as cffi
            self._cffi = cffi
            self._session = cffi.AsyncSession()
        except ImportError:
            self._cffi = None
            self._session = None

    @property
    def available(self) -> bool:
        return self._cffi is not None

    async def fetch(self, url, *, headers, proxy, timeout) -> FetchResponse:
        proxies = {"http": proxy, "https": proxy} if proxy else None
        r = await self._session.get(
            url,
            headers=headers,
            impersonate=self._impersonate,
            proxies=proxies,
            timeout=timeout,
            allow_redirects=True,
        )
        return FetchResponse(
            status=r.status_code,
            headers=dict(r.headers),
            text=r.text,
            url=str(r.url),
            strategy=self.name,
        )

    async def aclose(self) -> None:
        if self._session is not None:
            await self._session.close()


class PlaywrightStrategy(FetchStrategy):
    """Headless Chromium. Used only to transparently pass JS challenges.

    We navigate, let the page settle, and return the rendered HTML. We do
    NOT interact with CAPTCHA widgets - those are classified and skipped
    upstream.
    """

    name = "playwright"

    def __init__(self, impersonate: str = "chrome") -> None:
        try:
            import playwright  # noqa: F401
            self._ok = True
        except ImportError:
            self._ok = False
        self._browser = None
        self._pw = None

    @property
    def available(self) -> bool:
        return self._ok

    async def _ensure_browser(self, proxy: Optional[str]):
        if self._browser is not None:
            return
        from playwright.async_api import async_playwright
        self._pw = await async_playwright().start()
        launch_kwargs = {"headless": True}
        if proxy:
            launch_kwargs["proxy"] = {"server": proxy}
        self._browser = await self._pw.chromium.launch(**launch_kwargs)

    async def fetch(self, url, *, headers, proxy, timeout) -> FetchResponse:
        await self._ensure_browser(proxy)
        context = await self._browser.new_context(
            user_agent=headers.get("User-Agent"),
            locale="en-US",
        )
        page = await context.new_page()
        try:
            resp = await page.goto(
                url, wait_until="networkidle", timeout=timeout * 1000
            )
            # Give a Cloudflare managed-challenge a moment to auto-resolve.
            await page.wait_for_timeout(1500)
            html = await page.content()
            status = resp.status if resp else 200
            hdrs = dict(resp.headers) if resp else {}
            return FetchResponse(status, hdrs, html, page.url, self.name)
        finally:
            await context.close()

    async def aclose(self) -> None:
        if self._browser is not None:
            await self._browser.close()
        if self._pw is not None:
            await self._pw.stop()


_REGISTRY = {
    "httpx": HttpxStrategy,
    "curl_cffi": CurlCffiStrategy,
    "playwright": PlaywrightStrategy,
}


def build_strategies(names: list[str], *, impersonate: str) -> list[FetchStrategy]:
    """Instantiate the requested strategies, in order, that are available."""
    built: list[FetchStrategy] = []
    for name in names:
        cls = _REGISTRY.get(name)
        if cls is None:
            continue
        strat = cls(impersonate=impersonate) if name != "httpx" else cls()
        if strat.available:
            built.append(strat)
    if not built:  # always guarantee at least a plain client
        built.append(HttpxStrategy())
    return built
