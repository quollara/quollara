"""Files, local or at an http(s) URL, read as CSV or Parquet."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import Literal

import pyarrow as pa

from quollara.core.dataset import Snapshot
from quollara.core.result import SnapshotInfo
from quollara.sources._fetch import Location, described, fetched, file_name
from quollara.sources._formats import Csv, Format, Parquet

type FileFormat = Literal["csv", "parquet"]
"""The formats :class:`File` reads."""


class File:
    """A file, local or at a URL, read as CSV or Parquet; each run checks a snapshot.

    Each run copies the file (a URL is downloaded), verifies that the copy is
    complete and that the file did not change while it was read, and parses
    the copy. The result records where the file is, when it was last
    modified, and the SHA-256 of the bytes checked. Nothing is retried: a
    failed read makes every check ``ERROR`` with the reason.

    CSV columns are text unless their type is declared in ``schema``, so
    values arrive exactly as written: ``01234`` stays ``01234``. A check that
    needs a number, such as a range, reports an ``ERROR`` on a text column,
    naming the column to declare. Parquet files carry their own types.
    Compressed files, such as ``.csv.gz``, are not supported yet.

    Creating a ``File`` reads nothing, so suites can be defined anywhere;
    problems with the file itself are reported when a run reads it.

    Example::

        orders = qa.sources.File("orders.csv", schema={"quantity": pa.int64()})
        events = qa.sources.File("https://example.org/exports/events.parquet")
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
            location: A local path, or an ``http://`` or ``https://`` URL.
                Redirects are followed; a password in the URL is never
                recorded.
            format: ``"csv"`` or ``"parquet"``. Inferred from the extension
                (``.csv``, ``.parquet``, or ``.pq``) when omitted.
            schema: CSV only: the type of each listed column, as a pyarrow
                type such as ``pa.int64()``. Other columns are text.
            null_values: CSV only: markers, besides an empty field, that mean
                a missing value, such as ``["NA"]``.
            delimiter: CSV only: the character between fields.
            name: Dataset name, used in results and reports. Defaults to the
                file name, the last segment of a URL's path.

        Raises:
            ValueError: If the location is neither a local path nor an http(s)
                URL, its name ends with a compression extension such as
                ``.gz`` (not supported yet), the format is
                unknown or cannot be inferred, CSV options are given for a
                Parquet file, ``delimiter`` is not one character, or ``name``
                is empty.
            TypeError: If a ``schema`` value is not a pyarrow type, or
                ``null_values`` is a single string.
        """
        self._location = _location(location)
        base_name = file_name(self._location)
        _require_uncompressed(base_name)
        self._format_name = format if format is not None else _format_of(base_name)
        self._format = _parser(self._format_name, schema, null_values, delimiter)
        self._name = name if name is not None else base_name
        if not self._name:
            raise ValueError("dataset name must be a non-empty string")

    @property
    def name(self) -> str:
        """Dataset name, used in results and reports."""
        return self._name

    def snapshot(self) -> Snapshot:
        """Copies the file, verifies the copy, and parses it.

        Returns:
            The file's data, recorded with its path or URL, its modification
            time (a URL's ``Last-Modified`` header), and the SHA-256 of the
            bytes parsed.

        Raises:
            SourceError: If the file cannot be read or downloaded, is
                incomplete, changes while it is read, or is not valid in its
                format.
        """
        with fetched(self._location) as copy:
            table = self._format.read(copy.path)
        info = SnapshotInfo(
            source=described(self._location),
            taken_at=_utc_now(),
            modified_at=copy.modified_at,
            sha256=copy.sha256,
        )
        return Snapshot(table, info)

    def __repr__(self) -> str:
        """Returns the file's location and format."""
        return f"File({described(self._location)!r}, format={self._format_name!r})"


def _location(location: str | os.PathLike[str]) -> Location:
    text = os.fspath(location)
    if "://" not in text:
        return Path(text).expanduser().absolute()
    scheme = text.split("://", 1)[0]
    if scheme.lower() in ("http", "https"):
        return text
    raise ValueError(
        f"File cannot read {scheme}:// locations; use a local path or an http(s) URL"
    )


def _require_uncompressed(name: str) -> None:
    match PurePath(name).suffix.lower():
        case ".gz" | ".bz2" | ".xz" | ".zst" | ".zip":
            raise ValueError(
                f"{name!r} is compressed; compressed files are not supported yet, "
                "so decompress it first"
            )


def _format_of(name: str) -> FileFormat:
    match PurePath(name).suffix.lower():
        case ".csv":
            return "csv"
        case ".parquet" | ".pq":
            return "parquet"
        case _:
            raise ValueError(
                f"cannot tell the format of {name!r} from its extension; "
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
