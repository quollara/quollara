"""Files, local, at an http(s) URL, or in object storage, read by a format."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pyarrow.fs as pafs

from quollara.core.dataset import Snapshot
from quollara.core.delivery import DeliveryKind, Looked
from quollara.core.format import Format
from quollara.core.result import (
    Consistency,
    FingerprintCovers,
    FingerprintKind,
    SourceFile,
    SourceInfo,
    SourceKind,
)
from quollara.sources._fetch import described, fetched, file_name, location_of, look
from quollara.sources._payload import read_file
from quollara.sources._reading import FormatName, Reading


class File:
    """One file, read by a format; each run reads it anew.

    The file can be local, at an ``http://`` or ``https://`` URL, or in
    object storage, at an ``s3://`` or ``gs://`` URI. Each run copies the
    file, checks that the copy is complete and that the file did not change
    while it was read, and parses the copy with the format. The run records
    where the file is, when it last changed, and the SHA-256 of the bytes
    checked, which is also the digest of its one file in ``source.files``.
    A file that cannot be read makes every check ``NOT_RUN``, with the
    reason.

    How the bytes are read is the format's alone: ``qa.formats.Csv(...)``
    holds every CSV setting, and Parquet files carry their own types. CSV
    columns are text unless the format says their types, so values stay as
    written: ``01234`` stays ``01234``. A delivery's expected schema checks
    the columns and never changes how they are read. A ZIP
    archive is read as its only file, or the one ``member=`` names.

    Object storage is reached with the platform's own credentials: the AWS
    chain (environment, profiles, instance and pod roles) for ``s3://``,
    Google Application Default Credentials for ``gs://``. Quollara takes no
    keys of its own, and records none. Creating a ``File`` reads nothing and
    connects to nothing.

    Example:
        ```python
        orders = qa.sources.File(
            "orders.csv", format=qa.formats.Csv(schema={"quantity": pa.int64()})
        )
        events = qa.sources.File("https://example.org/exports/events.parquet")
        prices = qa.sources.File("s3://landing/prices/prices_20261112.csv")
        ```
    """

    def __init__(
        self,
        location: str | os.PathLike[str],
        *,
        format: FormatName | Format | None = None,
        member: str | None = None,
        name: str | None = None,
        filesystem: pafs.FileSystem | None = None,
    ) -> None:
        """Describes a file to read, without reading it.

        Args:
            location: A local path, an ``http://`` or ``https://`` URL, or an
                ``s3://`` or ``gs://`` URI. A URL's password and query, such
                as a presigned URL's signature, are never recorded.
            format: ``"csv"``, ``"parquet"``, or a format reader such as
                ``qa.formats.Csv(delimiter=";")``, which holds every reading
                setting. By default, the file's extension decides, with the
                default settings. A custom reader gets the file's bytes as
                they are, even compressed ones or a ZIP file such as a
                workbook, unless the name ends in ``.zip`` or ``member=`` is
                given.
            member: The ZIP member to read; required when the archive holds
                more than one file. Its name decides the format.
            name: The dataset's name in results and reports; the file name
                by default.
            filesystem: For an ``s3://`` or ``gs://`` URI, a
                ``pyarrow.fs.FileSystem`` you configured, such as for a
                second account or an S3-compatible store. Without it, the
                store is reached through the URI with the platform's
                credentials.

        Raises:
            ValueError: If the location's scheme is not one of these, a
                filesystem is given for a location not in object storage,
                the name has a compression extension such as ``.gz`` and no
                custom reader is given, or the format is unknown or cannot
                be told.
            TypeError: If ``filesystem`` is not a ``pyarrow.fs.FileSystem``.
        """
        self._location = location_of(location, filesystem)
        base_name = file_name(self._location)
        self._reading = Reading.of(format, member=member)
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
        """Looks for the file without reading it.

        A local file is looked for with ``stat``, a URL with an HTTP
        ``HEAD``, a stored file by asking its store.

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
            source bytes. The fingerprint is the SHA-256 of the data read: for
            a ZIP file, the selected member's uncompressed bytes, so the same
            data zipped again has the same fingerprint; ``details`` records
            the selected member, its digest, and the parsing options.

        Raises:
            SourceError: If the file cannot be read or downloaded, is
                incomplete, changes while it is read, or is not valid in its
                format.
        """
        with fetched(self._location) as copy:
            read = read_file(copy, file_name(self._location), self._reading)
        parsed = read.result
        shown = described(self._location)
        info = SourceInfo(
            name=shown,
            kind=SourceKind.FILE,
            taken_at=_utc_now(),
            data_as_of=copy.copied_at,
            modified_at=copy.modified_at,
            fingerprint_kind=FingerprintKind.SHA256,
            fingerprint=read.sha256,
            fingerprint_covers=FingerprintCovers.FILE,
            consistency=Consistency.COPY,
            details=parsed.details,
            files=(SourceFile(shown, copy.size, copy.modified_at, copy.sha256),),
        )
        return Snapshot(parsed.table, info, parsed.declared)

    def __repr__(self) -> str:
        """Returns the file's location and format."""
        member = self._reading.member
        extra = f", member={member!r}" if member is not None else ""
        return f"File({described(self._location)!r}, format={self._reader!r}{extra})"


def _utc_now() -> datetime:
    return datetime.now(UTC)
