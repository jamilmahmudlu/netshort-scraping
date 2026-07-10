"""Output pipelines: de-duplication and CSV export."""

from .dedupe import Deduplicator
from .csv_exporter import CsvExporter

__all__ = ["Deduplicator", "CsvExporter"]
