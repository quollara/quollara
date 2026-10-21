"""Keeping each run's failing rows as a partition of a Parquet dataset."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence

import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq

from quollara.core.errors import ExportError
from quollara.core.export import FailingRows
from quollara.core.result import RunResult
from quollara.export._partitioning import PartitionField, PartitionLayout
from quollara.export._partitioning import PartitionKey as PartitionKey
from quollara.export._rows import PROVENANCE_KEY, from_table, to_table
from quollara.export._storage import Target, join
from quollara.export.destination import Destination

MANIFEST = "_manifest.json"
"""The file, written last, that marks a run's partition as complete."""


class ParquetDataset(Destination):
    """Keeps each run's failing rows as a new partition of a Parquet dataset.

    Each run writes its own directory under the root, and never touches
    earlier runs:

    ``<root>/run_date=2026-10-19/run_id=3f2a…/part-0.parquet``

    Data lake engines (DuckDB, Spark, Athena, Polars, pyarrow) read the root
    as one table across runs, with the partition keys as columns. Each part
    holds failing rows with the dataset's exact schema, plus a
    ``failed_checks`` column, and the run's provenance in its Parquet
    metadata. Every run writes at least one part, even when nothing failed.

    A ``_manifest.json``, written last, marks the partition as complete and
    lists its files, with the same provenance. A partition without one is incomplete,
    for example from a crashed run: Quollara never reads it back, but other
    readers do not know the convention. Earlier partitions are kept;
    removing them is the storage's retention policy.

    ``partition_names`` changes metadata column names without changing the
    dataset's columns. The root's ``_quollara_dataset.json`` reserves its
    layout, which every subsequent write must match. The first write to a
    new root must have only one writer; Arrow filesystems provide no portable
    conditional-create operation. The layout reservation remains even if a
    run fails, and is ignored by dataset readers. A root that already holds
    files without a layout is refused.

    Example::

        qa.export.ParquetDataset("s3://lake/quality/orders_failing_rows/")
        qa.export.ParquetDataset("failures/", partition_by=("suite", "run_date"))
    """

    def __init__(
        self,
        location: str | os.PathLike[str],
        *,
        partition_by: Sequence[PartitionKey] = ("run_date",),
        partition_names: Mapping[PartitionField, str] | None = None,
        filesystem: pafs.FileSystem | None = None,
        max_rows_per_file: int | None = None,
        limit: int | None = None,
    ) -> None:
        """Describes the dataset to write to, contacting nothing.

        Args:
            location: The dataset's root: a local directory, or an ``s3://``,
                ``gs://``, or ``abfs://`` URI. Credentials come from the
                environment. With ``filesystem``, a path within that
                filesystem.
            partition_by: The directories above each run's ``run_id=``
                directory, in order: any of ``"suite"``, ``"dataset"``, and
                ``"run_date"``, the UTC date the run started. ``()`` gives
                ``run_id=`` alone.
            partition_names: Optional physical column names for the selected
                partition keys and mandatory ``run_id``. For example,
                ``{"run_id": "quollara_run_id"}`` preserves a business column
                named ``run_id``. Unspecified names retain their logical names.
                Names must be distinct, start with an ASCII letter, and contain
                only ASCII letters, digits, or underscores. Every writer to a
                root must use the same effective layout, including key order.
            filesystem: A configured ``pyarrow.fs.FileSystem``.
            max_rows_per_file: The most rows per part file; None writes one
                part per run.
            limit: The most failing rows to keep per check, in read order.
                None keeps every failing row.

        Raises:
            ValueError: If a partition key is unknown or repeated, the
                location names a ``.parquet`` file, its scheme is not one
                pyarrow writes to, ``max_rows_per_file`` is not positive, or
                ``limit`` is negative, or partition names are invalid.
        """
        super().__init__(limit=limit)
        self._target = Target.of(location, filesystem)
        if self._target.name.lower().endswith(".parquet"):
            raise ValueError(
                f"{self._target.shown!r} names a file; a dataset's location is a "
                "directory. For one file, use qa.export.Parquet"
            )
        self._layout = PartitionLayout.of(partition_by, partition_names)
        if max_rows_per_file is not None and max_rows_per_file < 1:
            raise ValueError("max_rows_per_file must be positive")
        self._max_rows_per_file = max_rows_per_file
        self._partition: tuple[str, ...] | None = None

    @property
    def location(self) -> str:
        """The most recent run's partition, or the root before any run.

        Recorded as ``RunResult.exported_to``.
        """
        if self._partition is None:
            return self._target.shown
        return "/".join([self._target.shown.rstrip("/"), *self._partition])

    def _store(self, result: RunResult, failing: FailingRows) -> None:
        table = to_table(result, failing)
        self._layout.validate_columns(table.column_names)
        metadata = dict(table.schema.metadata or {})
        record = json.loads(metadata[PROVENANCE_KEY])
        record.update(self._layout.record())
        metadata[PROVENANCE_KEY] = json.dumps(record).encode()
        table = table.replace_schema_metadata(metadata)
        partition = self._layout.partition(result)
        try:
            filesystem, root = self._target.resolve()
            self._layout.ensure(filesystem, root)
            directory = join(root, *partition)
            try:
                files = self._write_parts(filesystem, directory, table)
                _write_manifest(filesystem, directory, table, files)
            except BaseException:
                _remove_quietly(filesystem, directory)
                raise
        except (OSError, pa.ArrowException) as exc:
            raise ExportError(str(exc)) from exc
        self._partition = partition

    def _load(self) -> FailingRows:
        assert self._partition is not None  # set with run_id by every receive
        try:
            filesystem, root = self._target.resolve()
            directory = join(root, *self._partition)
            with filesystem.open_input_stream(join(directory, MANIFEST)) as stream:
                manifest = json.loads(stream.read())
            parts = [
                pq.read_table(join(directory, name), filesystem=filesystem)
                for name in manifest["files"]
            ]
        except (OSError, pa.ArrowException) as exc:
            raise LookupError(
                f"{self.location} cannot be read back, or is incomplete: {exc}"
            ) from exc
        return from_table(pa.concat_tables(parts), manifest)

    def _write_parts(
        self, filesystem: pafs.FileSystem, directory: str, table: pa.Table
    ) -> list[str]:
        if filesystem.type_name == "local":
            filesystem.create_dir(directory, recursive=True)
        size = self._max_rows_per_file or max(table.num_rows, 1)
        # Always at least one part, so an empty run still records its schema.
        starts = range(0, max(table.num_rows, 1), size)
        files = [f"part-{number}.parquet" for number in range(len(starts))]
        for name, start in zip(files, starts, strict=True):
            _write_part(table.slice(start, size), join(directory, name), filesystem)
        return files


def _write_part(table: pa.Table, path: str, filesystem: pafs.FileSystem) -> None:
    pq.write_table(table, path, filesystem=filesystem)


def _write_manifest(
    filesystem: pafs.FileSystem, directory: str, table: pa.Table, files: list[str]
) -> None:
    # Written last: its presence means every part is complete.
    record = json.loads((table.schema.metadata or {})[b"quollara"])
    record.update(files=files, rows=table.num_rows)
    with filesystem.open_output_stream(join(directory, MANIFEST)) as stream:
        stream.write(json.dumps(record, indent=2).encode())


def _remove_quietly(filesystem: pafs.FileSystem, directory: str) -> None:
    # A failed run leaves no partial partition behind, as far as possible.
    try:
        if filesystem.get_file_info(directory).type != pafs.FileType.NotFound:
            filesystem.delete_dir(directory)
    except (OSError, pa.ArrowException):
        pass
