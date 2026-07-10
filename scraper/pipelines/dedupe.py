"""De-duplication.

Primary key is the stable ``series_id`` (the numeric id in the URL, which
is what NetShort itself keys on). A normalised (title) fallback catches the
rare case of a record with no id. New scrapers get dedupe for free.
"""

from __future__ import annotations

import re
from typing import Callable

from ..core.models import Series

_WS = re.compile(r"\s+")


def _norm_title(t: str) -> str:
    return _WS.sub(" ", (t or "").strip().lower())


class Deduplicator:
    def __init__(self) -> None:
        self._ids: set[str] = set()
        self._titles: set[str] = set()
        self.duplicates = 0

    def is_new(self, s: Series) -> bool:
        key = s.series_id or ""
        if key:
            if key in self._ids:
                self.duplicates += 1
                return False
            self._ids.add(key)
            return True
        # fallback: title-based
        t = _norm_title(s.title)
        if not t or t in self._titles:
            self.duplicates += 1
            return False
        self._titles.add(t)
        return True
