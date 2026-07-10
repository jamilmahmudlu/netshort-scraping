"""CSV export.

Writes UTF-8 with a BOM (so Excel opens non-ASCII titles correctly) and
quotes fields minimally - descriptions contain commas and newlines, which
the csv module handles safely.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable

from ..core.models import Series


class CsvExporter:
    def __init__(self, path: str) -> None:
        self.path = Path(path)

    def export(self, rows: Iterable[Series]) -> int:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fields = Series.csv_fields()
        n = 0
        with self.path.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, quoting=csv.QUOTE_MINIMAL)
            writer.writeheader()
            for s in rows:
                writer.writerow(s.to_row())
                n += 1
        return n
