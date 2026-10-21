"""Selecting a verified file's payload before format parsing."""

from __future__ import annotations

import hashlib
import tempfile
import zipfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePath

from quollara.core.errors import SourceError
from quollara.core.format import Format, ReadResult
from quollara.formats import Csv, Parquet
from quollara.sources._reading import (
    format_of,
    reader,
    reject_compressed_name,
)


@dataclass(frozen=True)
class Payload:
    """One format's bytes, possibly selected from a ZIP archive."""

    path: Path
    name: str
    details: dict[str, str]


def read_file(
    path: Path,
    name: str,
    file_format: Format | None,
    csv: Csv,
    member: str | None,
) -> ReadResult:
    """Reads one payload through the same pipeline for local files and CKAN.

    Returns:
        The table and archive/interpretation metadata.

    Raises:
        SourceError: If the payload cannot be selected or parsed completely.
    """
    # Quollara's own readers never read a ZIP file, so for them ZIP bytes
    # under another name are an archive. A custom reader may read a format
    # that is itself a ZIP file, such as a workbook, so it gets them as is.
    detect = file_format is None or isinstance(file_format, (Csv, Parquet))
    with selected_payload(path, name, member, detect=detect) as payload:
        try:
            chosen = (
                file_format
                if file_format is not None
                else reader(format_of(payload.name), csv)
            )
            result = chosen.read(payload.path)
        except ValueError as exc:
            raise SourceError(str(exc)) from exc
        return ReadResult(
            result.table,
            {**result.details, **payload.details},
        )


@contextmanager
def selected_payload(
    path: Path, name: str, member: str | None, *, detect: bool = True
) -> Generator[Payload]:
    """Selects a ZIP member, or yields an uncompressed file unchanged.

    The payload is an archive when its name ends in ``.zip``, or when its
    bytes are a ZIP file and either ``detect`` is true or ``member`` is
    given. Member paths are labels only: bytes are streamed into a generated
    temporary filename, never extracted to paths controlled by the archive.
    Reading to EOF verifies the selected member's ZIP CRC.

    Args:
        path: The verified local copy.
        name: The payload's file name, as the source knows it.
        member: The archive member to select, if the caller chose one.
        detect: Whether ZIP bytes under another name are an archive even
            without ``member``.

    Yields:
        The payload and its selected-member provenance, valid in the context.

    Raises:
        SourceError: If the archive is corrupt, ambiguous, empty, or missing
            the requested member, or a member was requested for a plain file.
    """
    opens = detect or member is not None
    archive = _zip_name(name) or (opens and zipfile.is_zipfile(path))
    if not archive:
        if member is not None:
            raise SourceError(
                "member was specified, but the source is not a ZIP archive"
            )
        yield Payload(path, name, {})
        return
    try:
        with zipfile.ZipFile(path) as zipped:
            entries = [entry for entry in zipped.infolist() if not entry.is_dir()]
            if member is None:
                if len(entries) != 1:
                    names = ", ".join(repr(entry.filename) for entry in entries)
                    raise SourceError(
                        f"ZIP archive has {len(entries)} file members; select one "
                        f"with member=; members: {names}"
                    )
                selected = entries[0]
            else:
                matches = [entry for entry in entries if entry.filename == member]
                if len(matches) != 1:
                    raise SourceError(
                        f"ZIP member {member!r} must identify exactly one file; "
                        f"found {len(matches)} matches"
                    )
                selected = matches[0]
            reject_compressed_name(selected.filename)
            with tempfile.TemporaryDirectory(prefix="quollara-member-") as directory:
                output = Path(directory) / "payload"
                digest = hashlib.sha256()
                size = 0
                with zipped.open(selected) as source, output.open("wb") as target:
                    while chunk := source.read(1024 * 1024):
                        target.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                if size != selected.file_size:
                    raise SourceError(
                        f"ZIP member {selected.filename!r} is incomplete: "
                        f"{selected.file_size} bytes expected, {size} received"
                    )
                yield Payload(
                    output,
                    selected.filename,
                    {
                        "member": selected.filename,
                        "member_sha256": digest.hexdigest(),
                    },
                )
    except (
        zipfile.BadZipFile,
        OSError,
        RuntimeError,
        NotImplementedError,
        ValueError,
    ) as exc:
        raise SourceError(f"could not read the ZIP archive: {exc}") from exc


def _zip_name(name: str) -> bool:
    return PurePath(name).suffix.lower() == ".zip"
