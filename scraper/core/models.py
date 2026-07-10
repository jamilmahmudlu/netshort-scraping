"""Canonical, site-agnostic data model for a scraped record.

Every scraper normalises its site-specific payload into a :class:`Series`
so that downstream pipelines (dedupe, CSV export) never need to know which
site the data came from.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass(slots=True)
class Series:
    """One publicly listed series/drama.

    The field order here is also the CSV column order (see
    :meth:`csv_fields`), so keep the required output fields first.
    """

    # --- required output fields -----------------------------------
    series_id: str            # stable unique key used for de-duplication
    title: str
    url: str
    cover_image_url: str = ""
    description: str = ""
    # --- "if available" fields ----------------------------------------
    genre: str = ""                       # primary category / genre
    number_of_episodes: Optional[int] = None
    status: str = ""                      # Ongoing / Completed / ""
    tags: str = ""                        # all labels, "|"-joined
    ranking: str = ""                     # rank/score if surfaced
    language: str = ""                    # locale of this listing (en, zh, ...)
    # --- provenance ----------------------------------------------------
    source: str = ""                      # which scraper produced this
    enriched: bool = False                # whether detail-page data was merged

    # Ordered list of columns for the CSV export.
    _CSV_FIELDS = (
        "series_id",
        "title",
        "url",
        "cover_image_url",
        "description",
        "genre",
        "number_of_episodes",
        "status",
        "tags",
        "ranking",
        "language",
        "source",
    )

    @classmethod
    def csv_fields(cls) -> tuple[str, ...]:
        return cls._CSV_FIELDS

    def to_row(self) -> dict:
        d = asdict(self)
        return {k: ("" if d.get(k) is None else d.get(k)) for k in self._CSV_FIELDS}

    def merge(self, other: "Series") -> None:
        """Fill any empty field on ``self`` from ``other`` (in place).

        Used when an enrichment pass produces a richer record for a series
        we already discovered - we never overwrite non-empty values.
        """
        for f in self.__slots__:  # type: ignore[attr-defined]
            if f.startswith("_"):
                continue
            cur = getattr(self, f)
            new = getattr(other, f, None)
            if (cur in ("", None, False)) and new not in ("", None, False):
                setattr(self, f, new)
