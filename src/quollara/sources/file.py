"""Files, local or at an http(s) URL, read as CSV or Parquet."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import pyarrow as pa

from quollara.core.dataset import Snapshot
from quollara.core.delivery import DeliveryKind, Looked
from quollara.core.format import Format
from quollara.core.result import (
    Consistency,
    FingerprintCovers,
    FingerprintKind,
    SnapshotInfo,
    SourceKind,
)
from quollara.sources._fetch import described, fetched, file_name, location_of, look
from quollara.sources._payload import read_file
from quollara.sources._reading import FormatName, Reading


class File:
    """A file, local or at a URL, read as CSV or Parquet; each run reads it anew.

    Each run copies the file, checks that the copy is complete and that the
    file did not change while it was read, and parses the copy. The run
    records where the file is, when it last changed, and the SHA-256 of the
    bytes checked. A file that cannot be read makes every check ``ERROR``,
    with the reason.

    CSV columns are text unless ``schema`` declares their types, so values
    stay as written: ``01234`` stays ``01234``. Parquet files carry their own
    types. A ZIP archive is read as its only file, or the one ``member=``
    names. Creating a ``File`` reads nothing.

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
            location: A local path, or an ``http://`` or ``https://`` URL. A
                password in the URL is never recorded.
            format: ``"csv"``, ``"parquet"``, or a format reader such as
                ``qa.formats.Csv(encoding="cp1252")``, which then holds every
                CSV setting. By default, the file's extension decides. A
                custom reader gets the file's bytes as they are, even
                compressed ones or a ZIP file such as a workbook, unless the
                name ends in ``.zip`` or ``member=`` is given.
            schema: CSV only: the types of some columns, such as
                ``{"quantity": pa.int64()}``. Other columns are text.
            null_values: CSV only: text that means a missing value, besides
                an empty field, such as ``["NA"]``.
            delimiter: CSV only: the character between fields; a comma by
                default.
            encoding: CSV only: the text encoding; UTF-8 by default. Bytes
                that do not decode fail the read.
            member: The ZIP member to read; required when the archive holds
                more than one file. Its name decides the format.
            name: The dataset's name in results and reports; the file name
                by default.

        Raises:
            ValueError: If the location is not a local path or an http(s)
                URL, the name has a compression extension such as ``.gz``
                and no custom reader is given, the format is unknown or
                cannot be told, CSV options are given for Parquet, or another
                option is invalid.
            TypeError: If a ``schema`` value is not a pyarrow type, or
                ``null_values`` is a single string.
        """
        self._location = location_of(location)
        base_name = file_name(self._location)
        self._reading = Reading.of(
            format,
            schema=schema,
            null_values=null_values,
            delimiter=delimiter,
            encoding=encoding,
            member=member,
        )
        self._reader = self._reading.known_reader(base_name)
        self._name = name if name is not None else base_name
        if not self._name:
            raise ValueError("dataset name must be a non-empty string")

    @property
    def name(self) -> str:
        """Dataset name, used in results and reports."""
        return self._name

    @property
    def delivery_kind(self) -> DeliveryKind:
        """A file: ``qa.delivery.File()`` or ``FileChangedSince()`` finds it."""
        return "file"

    def look(self) -> Looked:
        """Looks for the file without reading it: ``stat``, or an HTTP ``HEAD``.

        Returns:
            The file with its size and modification time, or why it is not
            there.

        Raises:
            SourceError: If it could not look, such as for a permission or a
                network failure.
        """
        return look(self._location)

    def snapshot(self) -> Snapshot:
        """Copies the file, verifies the copy, and parses it.

        Returns:
            The file's data, recorded with its path or URL, its modification
            time (a URL's ``Last-Modified`` header), and the SHA-256 of the
            source bytes. For ZIP files, the fingerprint identifies the archive;
            ``details`` records the selected member, its uncompressed digest,
            and the parsing options.

        Raises:
            SourceError: If the file cannot be read or downloaded, is
                incomplete, changes while it is read, or is not valid in its
                format.
        """
        with fetched(self._location) as copy:
            parsed = read_file(copy.path, file_name(self._location), self._reading)
        info = SnapshotInfo(
            source=described(self._location),
            source_kind=SourceKind.FILE,
            taken_at=_utc_now(),
            data_as_of=copy.copied_at,
            modified_at=copy.modified_at,
            fingerprint_kind=FingerprintKind.SHA256,
            fingerprint=copy.sha256,
            fingerprint_covers=FingerprintCovers.FILE,
            consistency=Consistency.COPY,
            details=parsed.details,
        )
        return Snapshot(parsed.table, info, parsed.declared, parsed.untyped)

    def __repr__(self) -> str:
        """Returns the file's location and format."""
        member = self._reading.member
        extra = f", member={member!r}" if member is not None else ""
        return f"File({described(self._location)!r}, format={self._reader!r}{extra})"


def _utc_now() -> datetime:
    return datetime.now(UTC)
