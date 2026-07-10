"""Anti-bot detection and browser-fingerprint generation.

Two responsibilities, both core to not getting blocked:

1. :class:`FingerprintProvider` produces coherent, realistic browser
   header sets (User-Agent + matching ``sec-ch-ua`` / ``Accept`` / etc.)
   and rotates them. Sending a plausible header fingerprint is what keeps
   a request from being flagged before it even reaches the origin.

2. :class:`AntiBotDetector` inspects a response and classifies it:
   OK / BLOCKED / CHALLENGE / CAPTCHA / RESTRICTED. The fetcher uses that
   verdict to decide whether to retry, rotate proxy, escalate to a browser,
   or - for CAPTCHA / login / payment - *stop and skip* (we detect and avoid restricted areas, we do not break them).
"""

from __future__ import annotations

import enum
import random
from dataclasses import dataclass


class Verdict(enum.Enum):
    OK = "ok"
    BLOCKED = "blocked"        # hard block / ban / rate-limit (403, 429, 503)
    CHALLENGE = "challenge"    # JS challenge (Cloudflare "Just a moment")
    CAPTCHA = "captcha"        # interactive CAPTCHA - do not solve, skip
    RESTRICTED = "restricted"  # login / payment wall - skip
    EMPTY = "empty"            # soft block: 200 but no usable content


@dataclass
class Classification:
    verdict: Verdict
    reason: str

    @property
    def ok(self) -> bool:
        return self.verdict is Verdict.OK

    @property
    def should_skip(self) -> bool:
        """Restricted areas we are explicitly told not to scrape."""
        return self.verdict in (Verdict.CAPTCHA, Verdict.RESTRICTED)

    @property
    def needs_browser(self) -> bool:
        """A JS challenge that a headless browser may transparently pass."""
        return self.verdict is Verdict.CHALLENGE


_CHALLENGE_MARKERS = (
    "just a moment",
    "challenge-platform",
    "cf_chl_opt",
    "enable javascript and cookies to continue",
    "checking your browser before accessing",
)
_CAPTCHA_MARKERS = (
    "g-recaptcha",
    "h-captcha",
    "hcaptcha.com",
    "recaptcha/api",
    "cf-turnstile",
    "challenges.cloudflare.com/turnstile",
)
# NOTE: we deliberately do NOT infer "restricted" from body phrases like
# "please log in" - those strings appear as ordinary UI chrome (login
# buttons, premium-episode CTAs) on fully public pages, and matching them
# wrongly skips good data. A genuine login/payment wall shows up as an HTTP
# 401/402 or a redirect, which we key on instead.


class AntiBotDetector:
    def classify(
        self,
        status: int,
        headers: dict,
        body: str,
        *,
        expect_html: bool = True,
    ) -> Classification:
        h = {k.lower(): (v or "") for k, v in headers.items()}
        text = (body or "").lower()

        # 1. CAPTCHA takes priority - we must not attempt to solve it.
        if any(m in text for m in _CAPTCHA_MARKERS):
            return Classification(Verdict.CAPTCHA, "captcha widget present")

        # 2. Cloudflare / generic JS challenge.
        cf_mitigated = h.get("cf-mitigated", "").lower() == "challenge"
        if cf_mitigated or any(m in text for m in _CHALLENGE_MARKERS):
            return Classification(Verdict.CHALLENGE, "js challenge page")

        # 3. Restricted / gated content - only a hard auth/payment status.
        if status in (401, 402):
            return Classification(Verdict.RESTRICTED, f"login/payment required ({status})")
        if status == 429:
            return Classification(Verdict.BLOCKED, "rate limited (429)")
        if status in (403, 406):
            return Classification(Verdict.BLOCKED, f"forbidden ({status})")
        if status in (500, 502, 503, 520, 521, 522, 523, 525):
            return Classification(Verdict.BLOCKED, f"server/edge error ({status})")

        # 5. Soft block: a 200 with an empty/degenerate body.
        if expect_html and status == 200 and len(text.strip()) < 200:
            return Classification(Verdict.EMPTY, "suspiciously small 200 body")

        if 200 <= status < 300:
            return Classification(Verdict.OK, "ok")
        return Classification(Verdict.BLOCKED, f"unexpected status {status}")


class FingerprintProvider:
    """Generates coherent browser header sets and rotates them."""

    def __init__(self, user_agents: list[str]) -> None:
        self._user_agents = user_agents or [""]

    def _ch_ua(self, ua: str) -> str:
        # Derive a plausible sec-ch-ua from the Chrome major version in the UA.
        version = "126"
        marker = "Chrome/"
        if marker in ua:
            version = ua.split(marker, 1)[1].split(".", 1)[0]
        return (
            f'"Chromium";v="{version}", "Google Chrome";v="{version}", '
            f'"Not.A/Brand";v="24"'
        )

    def _platform(self, ua: str) -> str:
        if "Windows" in ua:
            return '"Windows"'
        if "Linux" in ua:
            return '"Linux"'
        return '"macOS"'

    def headers(self, *, referer: str | None = None) -> dict[str, str]:
        ua = random.choice(self._user_agents)
        h = {
            "User-Agent": ua,
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
            "Upgrade-Insecure-Requests": "1",
            "sec-ch-ua": self._ch_ua(ua),
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": self._platform(ua),
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none" if not referer else "same-origin",
            "Sec-Fetch-User": "?1",
            "Connection": "keep-alive",
        }
        if referer:
            h["Referer"] = referer
        return h
