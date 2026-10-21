"""Reusable interpretations of file payloads, independent of their sources."""

from quollara.formats.csv import Csv
from quollara.formats.parquet import Parquet

__all__ = ["Csv", "Parquet"]
