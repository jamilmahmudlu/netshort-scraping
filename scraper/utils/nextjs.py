"""Helpers for extracting data from Next.js App Router pages.

Next.js streams server-rendered data into the HTML as a series of
``self.__next_f.push([1,"<escaped-json-chunk>"])`` calls (the "Flight"
/ RSC payload). This module reassembles that payload and pulls structured
objects out of it. It is site-agnostic - any Next.js site (a whole class
of scrape targets) can reuse it.
"""

from __future__ import annotations

import json
import re
from typing import Optional

_PUSH = re.compile(r'self\.__next_f\.push\(\[1,\s*"((?:[^"\\]|\\.)*)"\]\)')


def decode_flight(html: str) -> str:
    """Reassemble the RSC/Flight payload into one decoded string."""
    parts: list[str] = []
    for m in _PUSH.finditer(html):
        try:
            parts.append(json.loads('"' + m.group(1) + '"'))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def match_brace_object(s: str, brace_index: int) -> Optional[str]:
    """Return the balanced ``{...}`` substring starting at ``brace_index``.

    String-aware, so braces inside JSON string values are ignored.
    """
    if brace_index < 0 or brace_index >= len(s) or s[brace_index] != "{":
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(brace_index, len(s)):
        c = s[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return s[brace_index : i + 1]
    return None


def find_object(blob: str, needle: str, start_marker: str) -> Optional[dict]:
    """Find and JSON-parse the object that contains ``needle``.

    ``start_marker`` is the literal prefix every candidate object begins
    with (e.g. ``'{"shortPlayLibraryId"'``). We locate ``needle``, walk
    back to the closest preceding ``start_marker``, then brace-match forward
    and parse.
    """
    pos = blob.find(needle)
    if pos == -1:
        return None
    start = blob.rfind(start_marker, 0, pos + len(needle))
    if start == -1:
        return None
    raw = match_brace_object(blob, start)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None
