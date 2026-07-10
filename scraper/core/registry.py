"""Scraper registry.

New sites register themselves with ``@register("name")``. The CLI resolves
a scraper purely by name, so nothing in the framework hard-codes NetShort.
"""

from __future__ import annotations

from typing import Type

_REGISTRY: dict[str, Type] = {}


def register(name: str):
    def decorator(cls):
        cls.name = name
        _REGISTRY[name] = cls
        return cls
    return decorator


def get_scraper(name: str):
    if name not in _REGISTRY:
        raise KeyError(
            f"unknown scraper '{name}'. available: {sorted(_REGISTRY)}"
        )
    return _REGISTRY[name]


def available() -> list[str]:
    return sorted(_REGISTRY)
