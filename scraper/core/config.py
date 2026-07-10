"""Runtime configuration.

Values are resolved with the precedence: explicit kwargs > environment
variables > ``.env`` file > built-in defaults. Keeping this in one place
means every component (fetcher, proxy pool, scrapers) is configured the
same way and a new deployment only touches ``.env``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader (avoids a hard dependency on python-dotenv)."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


# A small pool of realistic, current desktop User-Agents. The header
# fingerprint (see antibot.py) is rotated in lockstep with these.
DEFAULT_USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]


@dataclass
class Settings:
    # proxies
    proxies: list[str] = field(default_factory=list)
    proxy_rotation: str = "round_robin"
    proxy_max_failures: int = 3
    proxy_cooldown: float = 60.0
    # politeness
    crawl_delay: float = 1.0
    concurrency: int = 4
    # fetch engine
    fetch_strategies: list[str] = field(
        default_factory=lambda: ["curl_cffi", "httpx"]
    )
    impersonate: str = "chrome"
    timeout: float = 30.0
    max_retries: int = 4
    backoff_base: float = 1.5
    user_agents: list[str] = field(default_factory=lambda: list(DEFAULT_USER_AGENTS))
    # behaviour
    respect_robots: bool = True
    enrich_limit: int = 400
    output_dir: str = "output"
    # optional locale filter (e.g. ["en"]); empty = keep every language
    languages: list[str] = field(default_factory=list)

    @classmethod
    def from_env(cls, **overrides) -> "Settings":
        _load_dotenv()
        s = cls(
            proxies=_split(os.getenv("PROXIES", "")),
            proxy_rotation=os.getenv("PROXY_ROTATION", "round_robin"),
            proxy_max_failures=int(os.getenv("PROXY_MAX_FAILURES", "3")),
            proxy_cooldown=float(os.getenv("PROXY_COOLDOWN", "60")),
            crawl_delay=float(os.getenv("CRAWL_DELAY", "1.0")),
            concurrency=int(os.getenv("CONCURRENCY", "4")),
            fetch_strategies=_split(os.getenv("FETCH_STRATEGIES", "curl_cffi,httpx")),
            impersonate=os.getenv("IMPERSONATE", "chrome"),
            timeout=float(os.getenv("TIMEOUT", "30")),
            max_retries=int(os.getenv("MAX_RETRIES", "4")),
            respect_robots=os.getenv("RESPECT_ROBOTS", "1") not in ("0", "false", "no"),
            enrich_limit=int(os.getenv("ENRICH_LIMIT", "400")),
            output_dir=os.getenv("OUTPUT_DIR", "output"),
            languages=_split(os.getenv("LANGUAGES", "")),
        )
        for k, v in overrides.items():
            if v is not None and hasattr(s, k):
                setattr(s, k, v)
        return s
