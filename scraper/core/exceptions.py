"""Exception hierarchy shared across the framework."""


class ScraperError(Exception):
    """Base class for all framework errors."""


class FetchError(ScraperError):
    """A request could not be completed after exhausting retries/strategies."""


class BlockedError(FetchError):
    """The response was identified as an anti-bot block or ban (403/429/...)."""


class ChallengeError(FetchError):
    """A JS/interactive challenge (e.g. Cloudflare) stands between us and data."""


class CaptchaError(ChallengeError):
    """A CAPTCHA was detected. We do not attempt to solve these; the fetcher skips them."""


class RestrictedError(FetchError):
    """Content sits behind login / payment / other restricted area - skipped."""
