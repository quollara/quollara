"""Folders of files, local or in object storage, read as one table."""

from __future__ import annotations

import fnmatch
import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.fs as pafs

from quollara.core.dataset import Dataset, Snapshot
from quollara.core.delivery import DeliveryKind, Looked
from quollara.core.errors import DatasetNotFoundError, ErrorType, SourceError
from quollara.core.format import Format
from quollara.core.layouts import FileLayout
from quollara.core.result import (
    Consistency,
    FingerprintCovers,
    FingerprintKind,
    Scalar,
    SourceFile,
    SourceInfo,
    SourceKind,
)
from quollara.sources._fetch import (
    Stored,
    described,
    fetched,
    location_of,
    store_error,
    store_of,
    stored_file,
)
from quollara.sources._payload import read_file
from quollara.sources._reading import FormatName, Reading


@dataclass(frozen=True, slots=True)
class _Entry:
    """A file found in the folder: its path there, and what the place says."""

    path: str
    location: str
    size: int | None
    modified_at: datetime | None
    values: Mapping[str, Scalar]


class Folder:
    """The files in a folder, read with one format into one table.

    The folder can be local, or in object storage at an ``s3://`` or
    ``gs://`` URI. Without a layout, its files are those directly in it.
    With one, they are the files whose paths follow it, at any depth, and
    the values their names hold are columns of their rows, after the
    file's own columns. Names starting with ``.`` or ``_``, such as
    ``_SUCCESS``, are never files of the folder.

    Each run lists the files, copies and checks each one as
    ``File`` does, reads them, and lists the folder
    again: a folder that changed while it was read fails the read, so a run
    never checks half a delivery. Every file must have the same columns, of
    the same types; a file that differs fails the read, naming it. The run
    records the folder, the newest file's modification time, and one
    SHA-256 for the data read: of each file's content, sorted, so the same
    files sent again under other names have the same fingerprint.

    Example:
        ```python
        holdings = qa.sources.Folder(
            "s3://lake/raw/holdings/",
            format=qa.formats.Parquet(),
            layout=qa.layouts.Hive(file_date=pa.date32()),
        )
        ```

    With a delivery, ``qa.delivery.FilePartition(file_date=run_date)`` lists
    and reads only that day's files. Creating a folder reads nothing and
    connects to nothing.
    """

    def __init__(
        self,
        location: str | os.PathLike[str],
        *,
        format: FormatName | Format,
        layout: FileLayout | None = None,
        files: str = "*",
        name: str | None = None,
        filesystem: pafs.FileSystem | None = None,
    ) -> None:
        """Describes a folder to read, without reading it.

        Args:
            location: A local folder, or the URI of one in a store, such
                as ``s3://lake/raw/holdings/`` or ``sftp://host/outbound/``.
            format: How each file is read: ``"csv"``, ``"parquet"``, or a
                format reader such as ``qa.formats.Csv(delimiter=";")``.
            layout: How file and folder names hold column values, such as
                ``qa.layouts.Hive(file_date=pa.date32())``; None for the
                files directly in the folder.
            files: Which file names are read, as a pattern with ``*``, such
                as ``"*.parquet"``; every name by default.
            name: The dataset's name in results and reports; the folder's
                name by default.
            filesystem: For a store's URI, a ``pyarrow.fs.FileSystem`` you
                configured. Without it, the store is reached with the
                platform's credentials.

        Raises:
            ValueError: If the location is an http(s) URL or has an unknown
                scheme, a filesystem is given for a local folder, the format
                is unknown, or the name is empty.
            TypeError: If the layout is not a layout from ``qa.layouts``, or
                ``files`` is not text.
        """
        place = location_of(location, filesystem)
        if isinstance(place, str):
            raise ValueError("a folder is local, or in a store, as at an s3:// URI")
        if layout is not None and not isinstance(layout, FileLayout):
            raise TypeError(
                f"layout must be a layout from qa.layouts, got {type(layout).__name__}"
            )
        if not isinstance(files, str) or not files:
            raise TypeError("files must be a name pattern, such as '*.parquet'")
        self._place = place
        self._reading = Reading.of(format)
        reader = self._reading.chosen_reader()
        if reader is None:
            raise ValueError("format must be given for a folder")
        self._reader = reader
        self._layout = layout
        self._files = files
        shown = self._shown("")
        self._name = name if name is not None else _last(shown)
        if not self._name:
            raise ValueError("dataset name must be a non-empty string")

    @property
    def name(self) -> str:
        """Dataset name, used in results and reports."""
        return self._name

    @property
    def delivery_kind(self) -> DeliveryKind:
        """A folder: ``qa.delivery.Folder()`` or ``FilePartition()`` finds it."""
        return "folder"

    @property
    def partition_columns(self) -> Mapping[str, pa.DataType]:
        """The columns the layout's names hold; none without a layout."""
        return {} if self._layout is None else self._layout.columns

    def partition(self, values: Mapping[str, Scalar]) -> Dataset:
        """Returns the files for these values, as a dataset of their own.

        Its rows are those of the files whose names hold the values. Creating
        it reads nothing.

        Raises:
            ValueError: If a value names no column of the layout.
        """
        unknown = sorted(set(values) - set(self.partition_columns))
        if unknown:
            raise ValueError(f"the layout has no column {', '.join(unknown)}")
        return _Part(self, dict(values))

    def look(self) -> Looked:
        """Lists the folder's files without reading them.

        Raises:
            SourceError: If it could not list them.
        """
        return self._look({})

    def snapshot(self) -> Snapshot:
        """Lists, copies, verifies and reads every file of the folder.

        Raises:
            DatasetNotFoundError: If the folder, or any file of it, is not
                there.
            SourceError: If a file cannot be read, files differ in their
                columns, or the folder changed while it was read.
        """
        return self._snapshot({})

    def __repr__(self) -> str:
        """Returns the folder's location, format and layout."""
        layout = "" if self._layout is None else f", layout={self._layout!r}"
        files = "" if self._files == "*" else f", files={self._files!r}"
        return f"Folder({self._shown('')!r}, format={self._reader!r}{layout}{files})"

    def _shown(self, prefix: str) -> str:
        if isinstance(self._place, Path):
            base = str(self._place)
            return f"{base}/{prefix}" if prefix else f"{base}/"
        uri = described(self._place).rstrip("/")
        return f"{uri}/{prefix}"

    def _resolved(self) -> tuple[pafs.FileSystem, str]:
        if isinstance(self._place, Path):
            return pafs.LocalFileSystem(), str(self._place)
        filesystem, path = store_of(self._place)
        return filesystem, path.rstrip("/")

    def _list(
        self, values: Mapping[str, Scalar]
    ) -> tuple[str, list[_Entry] | None, pafs.FileSystem, str]:
        """Lists the files for some values; None if their folder is not there."""
        prefix = "" if self._layout is None else self._layout.prefix(values)
        shown = self._shown(prefix)
        filesystem, base = self._resolved()
        root = f"{base}/{prefix}".rstrip("/")
        try:
            if filesystem.get_file_info(root).type != pafs.FileType.Directory:
                return shown, None, filesystem, base
            infos = filesystem.get_file_info(
                pafs.FileSelector(root, recursive=self._layout is not None)
            )
        except OSError as exc:
            raise store_error(f"{shown}: could not list the folder", exc) from exc
        entries = []
        for info in infos:
            if info.type != pafs.FileType.File:
                continue
            path = info.path[len(base) :].lstrip("/")
            parts = path.split("/")
            if any(part.startswith((".", "_")) for part in parts):
                continue
            if not fnmatch.fnmatchcase(parts[-1], self._files):
                continue
            found: dict[str, Scalar] = {}
            if self._layout is not None:
                matched = self._layout.match(path)
                if matched is None:
                    continue
                if any(matched.get(k) != v for k, v in values.items()):
                    continue
                found = matched
            location = self._shown(path)
            info_file = stored_file(location, info)
            entries.append(
                _Entry(path, location, info_file.size, info_file.modified_at, found)
            )
        return shown, sorted(entries, key=lambda entry: entry.path), filesystem, base

    def _look(self, values: Mapping[str, Scalar]) -> Looked:
        shown, entries, _, _ = self._list(values)
        if entries is None:
            return Looked(shown, missing=f"no folder {shown}", reason="folder_missing")
        if not entries:
            reason, missing = self._nothing(shown, values)
            return Looked(shown, missing=missing, reason=reason)
        found = tuple(SourceFile(e.location, e.size, e.modified_at) for e in entries)
        return Looked(shown, found)

    def _nothing(self, shown: str, values: Mapping[str, Scalar]) -> tuple[str, str]:
        """Why a folder that is there holds nothing to read: a code, and words."""
        named = None if self._layout is None else self._layout.name(values)
        if named is not None:
            return "file_missing", f"no file {self._shown(named)}"
        if self._files != "*":
            return "files_missing", f"no files matching {self._files} in {shown}"
        return "folder_empty", f"no files in {shown}"

    def _snapshot(self, values: Mapping[str, Scalar]) -> Snapshot:
        shown, entries, filesystem, base = self._list(values)
        if entries is None:
            raise DatasetNotFoundError(f"no folder {shown}", reason="folder_missing")
        if not entries:
            reason, missing = self._nothing(shown, values)
            raise DatasetNotFoundError(missing, reason=reason)
        tables: list[pa.Table] = []
        digests: list[str] = []
        files: list[SourceFile] = []
        first: Any = None
        for entry in entries:
            location = (
                Path(f"{base}/{entry.path}")
                if isinstance(self._place, Path)
                else Stored(entry.location, filesystem)
            )
            with fetched(location) as copy:
                read = read_file(copy, _last(entry.path), self._reading)
            parsed = read.result
            if first is None:
                first = (entry, parsed)
            else:
                _same_columns(first[0], first[1].table, entry, parsed.table)
            tables.append(_with_values(entry, parsed.table, self.partition_columns))
            # Names are left out: they hold the delivery's values, which its
            # key records, while the fingerprint identifies its content.
            digests.append(f"{read.sha256}\n")
            files.append(
                SourceFile(entry.location, copy.size, entry.modified_at, copy.sha256)
            )
        _, again, _, _ = self._list(values)
        seen = [(e.path, e.size, e.modified_at) for e in entries]
        if again is None or [(e.path, e.size, e.modified_at) for e in again] != seen:
            raise SourceError(
                f"{shown}: the folder changed while it was read",
                error_type=ErrorType.UNAVAILABLE,
                helps="Run again once the delivery is complete.",
            )
        _, first_read = first
        times = [e.modified_at for e in entries if e.modified_at is not None]
        # The listing just confirmed the files are unchanged, so the read and
        # the data it holds are both as of this one moment.
        finished = datetime.now(UTC)
        info = SourceInfo(
            name=shown,
            kind=SourceKind.FILE,
            taken_at=finished,
            data_as_of=finished,
            modified_at=max(times) if times else None,
            fingerprint_kind=FingerprintKind.SHA256,
            fingerprint=hashlib.sha256("".join(sorted(digests)).encode()).hexdigest(),
            fingerprint_covers=FingerprintCovers.FILES,
            consistency=Consistency.COPY,
            details=first_read.details,
            files=tuple(files),
        )
        return Snapshot(pa.concat_tables(tables), info, first_read.declared)


class _Part:
    """The files of a folder for some values, as a dataset of their own."""

    def __init__(self, folder: Folder, values: Mapping[str, Scalar]) -> None:
        self._folder = folder
        self._values = values

    @property
    def name(self) -> str:
        """The folder's name."""
        return self._folder.name

    @property
    def delivery_kind(self) -> DeliveryKind:
        """A folder."""
        return "folder"

    def look(self) -> Looked:
        """Lists the files for the values, without reading them."""
        return self._folder._look(self._values)

    def snapshot(self) -> Snapshot:
        """Reads the files for the values, as the folder reads its files."""
        return self._folder._snapshot(self._values)


def _last(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


def _same_columns(
    first: _Entry, first_table: pa.Table, entry: _Entry, table: pa.Table
) -> None:
    """Refuses files of one folder that do not have the same columns."""
    if table.schema.equals(first_table.schema):
        return
    theirs, ours = (
        dict(zip(table.schema.names, table.schema.types, strict=True)),
        {f.name: f.type for f in first_table.schema},
    )
    differences = [f"no {name}" for name in ours if name not in theirs]
    differences += [f"{name} too" for name in theirs if name not in ours]
    differences += [
        f"{name} {theirs[name]}, not {kind}"
        for name, kind in ours.items()
        if name in theirs and theirs[name] != kind
    ]
    if not differences:
        differences = ["its columns in another order"]
    raise SourceError(
        f"{entry.path} does not have the columns of {first.path}: "
        f"{'; '.join(differences)}",
        error_type=ErrorType.INVALID_DATA,
        reason="files_columns_mismatch",
        details={"file": entry.path, "first_file": first.path},
    )


def _with_values(
    entry: _Entry, table: pa.Table, columns: Mapping[str, pa.DataType]
) -> pa.Table:
    """Adds the values the file's name holds, as columns after its own."""
    for name, data_type in columns.items():
        if name in table.column_names:
            raise SourceError(
                f"{entry.path} has a column {name}, which the layout also names",
                error_type=ErrorType.INVALID_DATA,
                reason="layout_column_in_file",
                details={"file": entry.path, "column": name},
            )
        repeated = pa.array([entry.values[name]] * table.num_rows, type=data_type)
        table = table.append_column(pa.field(name, data_type, nullable=False), repeated)
    return table
