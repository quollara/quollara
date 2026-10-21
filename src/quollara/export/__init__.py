"""Destinations for the rows that fail a run's checks.

Results and reports never contain data values. Pass a destination to
``qa.run(..., failing_rows=...)`` to keep the failing rows of the run's
snapshot, and read them back with ``all()`` or ``for_check()``. Every
destination works the same way; they differ only in where rows are kept.
"""

# Destinations depend only on quollara.core; the import contracts enforce it.

from quollara.export.destination import Destination
from quollara.export.memory import Memory
from quollara.export.parquet import Parquet
from quollara.export.parquet_dataset import ParquetDataset

__all__ = ["Destination", "Memory", "Parquet", "ParquetDataset"]
