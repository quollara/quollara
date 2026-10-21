"""Files, local or at an http(s) URL, read as CSV or Parquet."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import pyarrow as pa

from quollara.core.dataset import Snapshot
from quollara.core.format import Format
from quollara.core.result import SnapshotInfo
from quollara.sources._fetch import described, fetched, file_name, location_of
from quollara.sources._payload import read_file
from quollara.sources._reading import (
    FormatName,
    configured_format,
    reading_options,
)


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
    ZIP archives are supported; choose ``member=`` when an archive contains
    multiple files. Other compression formats, such as ``.csv.gz``, are not
    supported yet. CSV decoding is strict and defaults to UTF-8.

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
        format: FormatName | Format | None = None,
        schema: Mapping[str, pa.DataType] | None = None,
        null_values: Sequence[str] | None = None,
        delimiter: str | None = None,
        encoding: str | None = None,
        member: str | None = None,
        name: str | None = None,
    ) -> None:
        """Describes a file to read, without reading it.

        Args:
            location: A local path, or an ``http://`` or ``https://`` URL.
                Redirects are followed; a password in the URL is never
                recorded.
            format: ``"csv"``, ``"parquet"``, or a reusable format reader such
                as ``qa.formats.Csv(encoding="cp1252")``. Inferred from the
                extension when omitted. An explicit reader owns its parsing
                settings; do not also supply source-level CSV options. A
                custom reader gets the file's bytes as they are, even when
                they are a ZIP file, as a workbook is, unless the name ends
                in ``.zip`` or ``member=`` selects a member for it.
            schema: CSV only: the type of each listed column, as a pyarrow
                type such as ``pa.int64()``. Other columns are text.
            null_values: CSV only: markers, besides an empty field, that mean
                a missing value, such as ``["NA"]``.
            delimiter: CSV only: the character between fields, default comma.
            encoding: CSV only: explicit text encoding, such as ``"cp1252"``.
                UTF-8 by default. Invalid bytes fail the read; no replacement
                is performed.
            member: Exact ZIP member name. Required when the archive has
                multiple files. If omitted for a single-file archive, that
                member is selected. Format is inferred from the member name.
            name: Dataset name, used in results and reports. Defaults to the
                file name, the last segment of a URL's path.

        Raises:
            ValueError: If the location is neither a local path nor an http(s)
                URL, its name ends with a compression extension such as
                ``.gz`` (not supported yet), the format is
                unknown or cannot be inferred, CSV options are given for a
                Parquet file, ``delimiter`` is not one character, or ``name``
                is empty, or ``encoding`` is unknown.
            TypeError: If a ``schema`` value is not a pyarrow type, or
                ``null_values`` is a single string.
        """
        self._location = location_of(location)
        base_name = file_name(self._location)
        choice, self._csv = reading_options(
            format, schema, null_values, delimiter, encoding
        )
        self._reader = configured_format(base_name, choice, self._csv, member)
        self._member = member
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
            source bytes. For ZIP files, ``sha256`` identifies the archive;
            ``details`` records the selected member, its uncompressed digest,
            and the parsing options.

        Raises:
            SourceError: If the file cannot be read or downloaded, is
                incomplete, changes while it is read, or is not valid in its
                format.
        """
        with fetched(self._location) as copy:
            parsed = read_file(
                copy.path,
                file_name(self._location),
                self._reader,
                self._csv,
                self._member,
            )
        info = SnapshotInfo(
            source=described(self._location),
            taken_at=_utc_now(),
            modified_at=copy.modified_at,
            sha256=copy.sha256,
            details=parsed.details,
        )
        return Snapshot(parsed.table, info)

    def __repr__(self) -> str:
        """Returns the file's location and format."""
        extra = f", member={self._member!r}" if self._member is not None else ""
        return f"File({described(self._location)!r}, format={self._reader!r}{extra})"


def _utc_now() -> datetime:
    return datetime.now(UTC)
