"""Keeping a run's failing rows in Parquet, locally or in object storage."""

from __future__ import annotations

import os
from collections.abc import Mapping

import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq

from quollara.core.errors import ExportError
from quollara.core.export import FailingRows
from quollara.core.result import RunResult
from quollara.export._rows import (
    from_table,
    parquet_writable,
    provenance,
    provenance_of,
    to_table,
)
from quollara.export._storage import Target, write_file
from quollara.export.destination import Destination


class Parquet(Destination):
    """Keeps a run's failing rows in one Parquet file, replaced by each run that saves.

    The file holds every failing row once, in the dataset's columns and
    types, plus a ``failed_checks`` column listing the checks each row
    failed, with leading underscores if the dataset has a column of that
    name. A column Parquet cannot hold is left out, and listed in the run's
    ``result.failing_rows.left_out``. Its Parquet metadata, under the key
    ``quollara``, ties the rows to the run and the snapshot they came from.
    Any Parquet reader can read it.

    Each run that reads its data writes the file, even when nothing failed,
    and replaces it all at once, never half written. A run that saves
    nothing, because it could not read its data or write the file, leaves
    the earlier run's rows in place: check the run's
    ``result.failing_rows.saved``, or compare :attr:`run_id` with the run's.
    To keep every run, give each run its own path, or use
    :class:`~quollara.export.ParquetDataset`.

    Example::

        failures = qa.export.Parquet("failures/orders.parquet")
        result = qa.run(suite, failing_rows=failures)
        failures.all()

        qa.export.Parquet("s3://lake/quality/orders_failing_rows.parquet")
    """

    def __init__(
        self,
        location: str | os.PathLike[str],
        *,
        filesystem: pafs.FileSystem | None = None,
        limit: int | None = None,
    ) -> None:
        """Describes the file to write, contacting nothing.

        Args:
            location: A local path, or an ``s3://``, ``gs://``, or ``abfs://``
                URI, ending in ``.parquet``. Credentials come from the
                environment, as for the cloud's own tools. With
                ``filesystem``, a path within that filesystem.
            filesystem: A configured ``pyarrow.fs.FileSystem``, for example
                an S3-compatible endpoint, or an fsspec filesystem wrapped in
                ``pyarrow.fs.PyFileSystem``.
            limit: The most failing rows to keep per check, in read order.
                None keeps every failing row.

        Raises:
            ValueError: If the location does not end in ``.parquet``, its
                scheme is not one pyarrow writes to, or ``limit`` is negative.
        """
        super().__init__(limit=limit)
        self._target = Target.of(location, filesystem)
        if not self._target.name.lower().endswith(".parquet"):
            raise ValueError(
                f"{self._target.shown!r} must end in .parquet; to write a folder "
                "of files, use a dataset destination"
            )

    @property
    def location(self) -> str:
        """The file's absolute path or URI, recorded in ``RunResult.failing_rows``."""
        return self._target.shown

    def _store(self, result: RunResult, failing: FailingRows) -> Mapping[str, str]:
        writable, left_out = parquet_writable(failing)
        table = to_table(writable, provenance(result, writable, left_out=left_out))
        try:
            filesystem, path = self._target.resolve()
            write_file(filesystem, path, table)
        except (OSError, pa.ArrowException) as exc:
            raise ExportError(str(exc)) from exc
        return left_out

    def _load(self) -> FailingRows:
        try:
            filesystem, path = self._target.resolve()
            table = pq.read_table(path, filesystem=filesystem)
        except (OSError, pa.ArrowException) as exc:
            raise LookupError(f"could not read {self.location}: {exc}") from exc
        record = provenance_of(table.schema)
        held = record.get("run_id") if record is not None else None
        if record is None or held != self.run_id:
            raise LookupError(
                f"{self.location} now holds the failing rows of run {held!r}, not "
                f"of run {self.run_id!r}: another run has replaced it"
            )
        return from_table(table, record)
