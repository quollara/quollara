"""Files read as CSV or Parquet."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pyarrow as pa

from quollara.core.dataset import Snapshot
from quollara.core.result import SnapshotInfo
from quollara.sources._fetch import fetched
from quollara.sources._formats import Csv, Format, Parquet

type FileFormat = Literal["csv", "parquet"]
"""The formats :class:`File` reads."""


class File:
    """A file, read as CSV or Parquet; each run checks a snapshot of it.

    Each run copies the file, verifies that the copy is complete and that the
    file did not change while it was read, and parses the copy. The result
    records the file's path, when it was last modified, and the SHA-256 of
    the bytes checked.

    CSV columns are text unless their type is declared in ``schema``, so
    values arrive exactly as written: ``01234`` stays ``01234``. A check that
    needs a number, such as a range, reports an ``ERROR`` on a text column,
    naming the column to declare. Parquet files carry their own types.

    Creating a ``File`` reads nothing, so suites can be defined anywhere;
    problems with the file itself are reported when a run reads it.

    Example::

        orders = qa.sources.File("orders.csv", schema={"quantity": pa.int64()})
        events = qa.sources.File("exports/events.parquet")
    """

    def __init__(
        self,
        location: str | os.PathLike[str],
        *,
        format: FileFormat | None = None,
        schema: Mapping[str, pa.DataType] | None = None,
        null_values: Sequence[str] = (),
        delimiter: str = ",",
        name: str | None = None,
    ) -> None:
        """Describes a file to read, without reading it.

        Args:
            location: A local path.
            format: ``"csv"`` or ``"parquet"``. Inferred from the extension
                (``.csv``, ``.parquet``, or ``.pq``) when omitted.
            schema: CSV only: the type of each listed column, as a pyarrow
                type such as ``pa.int64()``. Other columns are text.
            null_values: CSV only: markers, besides an empty field, that mean
                a missing value, such as ``["NA"]``.
            delimiter: CSV only: the character between fields.
            name: Dataset name, used in results and reports. Defaults to the
                file name.

        Raises:
            ValueError: If the location is not a local path, the format is
                unknown or cannot be inferred, CSV options are given for a
                Parquet file, ``delimiter`` is not one character, or ``name``
                is empty.
            TypeError: If a ``schema`` value is not a pyarrow type, or
                ``null_values`` is a single string.
        """
        self._path = _local_path(location)
        self._format_name = format if format is not None else _format_of(self._path)
        self._format = _parser(self._format_name, schema, null_values, delimiter)
        self._name = name if name is not None else self._path.name
        if not self._name:
            raise ValueError("dataset name must be a non-empty string")

    @property
    def name(self) -> str:
        """Dataset name, used in results and reports."""
        return self._name

    def snapshot(self) -> Snapshot:
        """Copies the file, verifies the copy, and parses it.

        Returns:
            The file's data, recorded with its path, modification time, and
            the SHA-256 of the bytes parsed.

        Raises:
            SourceError: If the file cannot be read, changes while it is read,
                or is not valid in its format.
        """
        with fetched(self._path) as copy:
            table = self._format.read(copy.path)
        info = SnapshotInfo(
            source=str(self._path),
            taken_at=_utc_now(),
            modified_at=copy.modified_at,
            sha256=copy.sha256,
        )
        return Snapshot(table, info)

    def __repr__(self) -> str:
        """Returns the file's location and format."""
        return f"File({str(self._path)!r}, format={self._format_name!r})"


def _local_path(location: str | os.PathLike[str]) -> Path:
    text = os.fspath(location)
    if "://" in text:
        scheme = text.split("://", 1)[0]
        raise ValueError(f"File cannot read {scheme}:// locations; use a local path")
    return Path(text).expanduser().absolute()


def _format_of(path: Path) -> FileFormat:
    match path.suffix.lower():
        case ".csv":
            return "csv"
        case ".parquet" | ".pq":
            return "parquet"
        case _:
            raise ValueError(
                f"cannot tell the format of {path.name!r} from its extension; "
                "pass format='csv' or format='parquet'"
            )


def _parser(
    format: str,
    schema: Mapping[str, pa.DataType] | None,
    null_values: Sequence[str],
    delimiter: str,
) -> Format:
    match format:
        case "parquet":
            if schema or null_values or delimiter != ",":
                raise ValueError(
                    "schema, null_values, and delimiter apply to CSV files only; "
                    "Parquet files carry their own types"
                )
            return Parquet()
        case "csv":
            return _csv(schema or {}, null_values, delimiter)
        case _:
            raise ValueError(f"unknown format {format!r}; expected 'csv' or 'parquet'")


def _csv(
    schema: Mapping[str, pa.DataType], null_values: Sequence[str], delimiter: str
) -> Csv:
    if len(delimiter) != 1:
        raise ValueError("delimiter must be a single character")
    if isinstance(null_values, str):
        raise TypeError("null_values must be a sequence of strings, such as ['NA']")
    for column, data_type in schema.items():
        if not isinstance(data_type, pa.DataType):
            raise TypeError(
                f"schema[{column!r}] is a {type(data_type).__name__}, not a pyarrow "
                "type such as pa.int64()"
            )
    return Csv(dict(schema), tuple(null_values), delimiter)


def _utc_now() -> datetime:
    return datetime.now(UTC)
