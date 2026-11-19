"""How the names of files and folders hold column values, for a folder source.

Give one to ``qa.sources.Folder(layout=...)``:

- ``Hive(file_date=pa.date32())`` reads folders named ``file_date=2026-11-12``;
- ``Names("prices_{file_date:%Y%m%d}.csv")`` reads values written in names.

The values become columns of the files' rows, and
``qa.delivery.FilePartition(file_date=run_date)`` reads only the files for
them.
"""

from quollara.core.layouts import FileLayout, Hive, Names

__all__ = ["FileLayout", "Hive", "Names"]
