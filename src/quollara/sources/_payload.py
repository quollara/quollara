"""Selecting a verified file's payload before format parsing."""

from __future__ import annotations

import hashlib
import tempfile
import zipfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePath

from quollara.core.errors import ErrorType, SourceError
from quollara.core.format import ReadResult
from quollara.sources._fetch import Fetched
from quollara.sources._reading import Reading, ReadingError, reject_compressed_name


@dataclass(frozen=True)
class Payload:
    """One format's bytes, possibly selected from a ZIP archive.

    Attributes:
        path: Where the bytes are.
        name: Their file name: the member's, for an archive.
        details: Which member was selected, and its digest; empty for a
            file that is not an archive.
        sha256: The SHA-256 of the selected member's uncompressed bytes;
            None for a file that is not an archive, whose own digest is
            its copy's.
    """

    path: Path
    name: str
    details: dict[str, str]
    sha256: str | None = None


@dataclass(frozen=True, slots=True)
class FileRead:
    """One file, read.

    Attributes:
        result: The table, with how it was read and which archive member it
            came from.
        sha256: The SHA-256 of the bytes the format reader parsed: the
            selected member's, uncompressed, for an archive, and the file's
            own otherwise. The same data read from a file zipped again, or
            sent again under another name, has the same digest.
    """

    result: ReadResult
    sha256: str


def read_file(copy: Fetched, name: str, reading: Reading) -> FileRead:
    """Reads one fetched payload, the same way for every file source.

    Args:
        copy: The verified local copy.
        name: The payload's file name, as the source knows it.
        reading: How the source interprets its payloads.

    Returns:
        The table, with how it was read and which archive member it came
        from, and the digest of the bytes parsed.

    Raises:
        SourceError: If the payload cannot be selected or parsed completely.
    """
    member, detect = reading.member, reading.opens_zip_bytes
    with selected_payload(
        copy.path, name, member, detect=detect, built_in=reading.built_in
    ) as payload:
        try:
            reader = reading.reader_for(payload.name)
        except ReadingError as exc:
            raise exc.source_error() from exc
        result = reader.read(payload.path)
        return FileRead(
            ReadResult(
                result.table,
                {**result.details, **payload.details},
                result.declared,
            ),
            copy.sha256 if payload.sha256 is None else payload.sha256,
        )


@contextmanager
def selected_payload(
    path: Path,
    name: str,
    member: str | None,
    *,
    detect: bool = True,
    built_in: bool = True,
) -> Generator[Payload]:
    """Selects a ZIP member, or yields an uncompressed file unchanged.

    The payload is an archive when its name ends in ``.zip``, when
    ``member`` is given, or when ``detect`` is true and its bytes are a ZIP
    file. A payload declared an archive whose bytes are not a valid one is
    invalid data, whatever its name: a vendor's damaged or empty archive is
    the data's problem, not the definition's.

    Args:
        path: The verified local copy.
        name: The payload's file name, as the source knows it.
        member: The archive member to select, if the caller chose one.
        detect: Whether ZIP bytes under another name are an archive even
            without ``member``.
        built_in: Whether one of Quollara's own readers reads the payload;
            only they refuse a compressed member, such as ``.gz``.

    Yields:
        The payload and its selected-member provenance, valid in the context.

    Raises:
        SourceError: If the archive is corrupt, ambiguous, empty, or missing
            the requested member, or a member was requested from a file that
            is not a valid ZIP archive.
    """
    declared = _zip_name(name) or member is not None
    if not (declared or (detect and zipfile.is_zipfile(path))):
        yield Payload(path, name, {})
        return
    # zipfile's messages can name the archive's contents, so only their class
    # is said; the run logs them.
    try:
        zipped = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise SourceError(
            f"the file is not a valid ZIP archive ({type(exc).__name__})",
            error_type=ErrorType.INVALID_DATA,
            reason="data_invalid",
        ) from exc
    except (OSError, ValueError) as exc:
        raise SourceError(
            f"could not open the ZIP archive ({type(exc).__name__})"
        ) from exc
    with zipped, tempfile.TemporaryDirectory(prefix="quollara-member-") as directory:
        selected = _selected(zipped, member)
        if built_in:
            try:
                reject_compressed_name(selected.filename)
            except ReadingError as exc:
                raise exc.source_error() from exc
        # A member's path is only a label: its bytes go to a file name of our
        # own, never to a path the archive chooses.
        output = Path(directory) / "payload"
        digest = _copied(zipped, selected, output)
        yield Payload(
            output,
            selected.filename,
            {"member": selected.filename, "member_sha256": digest},
            digest,
        )


def _selected(zipped: zipfile.ZipFile, member: str | None) -> zipfile.ZipInfo:
    """Returns the member to read: the one named, or the archive's only file.

    What the archive holds is the data's to decide, so an archive without
    the member, or with several files and no ``member=``, cannot be read: a
    delivery records it as not readable, with its reason.
    """
    entries = [entry for entry in zipped.infolist() if not entry.is_dir()]
    if member is None:
        if not entries:
            raise SourceError(
                "ZIP archive has no file members",
                error_type=ErrorType.INVALID_DATA,
                reason="zip_member_missing",
            )
        if len(entries) > 1:
            names = ", ".join(repr(entry.filename) for entry in entries)
            raise SourceError(
                f"ZIP archive has {len(entries)} file members: {names}",
                error_type=ErrorType.INVALID_DATA,
                helps="Select one with member=.",
                reason="zip_member_ambiguous",
                details={"members": len(entries)},
            )
        return entries[0]
    matches = [entry for entry in entries if entry.filename == member]
    if not matches:
        raise SourceError(
            f"ZIP archive has no member {member!r}",
            error_type=ErrorType.INVALID_DATA,
            reason="zip_member_missing",
        )
    if len(matches) > 1:
        # Two members of one name cannot be told apart by any member=.
        raise SourceError(
            f"ZIP member {member!r} must identify exactly one file; "
            f"found {len(matches)} matches",
            error_type=ErrorType.INVALID_DATA,
            reason="zip_member_ambiguous",
            details={"members": len(matches)},
        )
    return matches[0]


def _copied(zipped: zipfile.ZipFile, selected: zipfile.ZipInfo, output: Path) -> str:
    """Copies a member's bytes to ``output``, verifying them.

    Reading to the end verifies the member's CRC.

    Returns:
        The SHA-256 digest of the member's bytes.
    """
    shown = repr(selected.filename)
    digest = hashlib.sha256()
    size = 0
    try:
        with zipped.open(selected) as source, output.open("wb") as target:
            while chunk := source.read(1024 * 1024):
                target.write(chunk)
                digest.update(chunk)
                size += len(chunk)
    except zipfile.BadZipFile as exc:
        raise SourceError(
            f"ZIP member {shown} is corrupt ({type(exc).__name__})",
            error_type=ErrorType.INVALID_DATA,
            reason="zip_member_corrupt",
        ) from exc
    except (RuntimeError, NotImplementedError) as exc:
        # zipfile reads no encrypted member, and only some compression methods.
        raise SourceError(
            f"ZIP member {shown} is encrypted or compressed in a way that cannot "
            f"be read ({type(exc).__name__})",
            error_type=ErrorType.NOT_SUPPORTED,
        ) from exc
    except (OSError, ValueError) as exc:
        raise SourceError(
            f"could not read ZIP member {shown} ({type(exc).__name__})"
        ) from exc
    if size != selected.file_size:
        raise SourceError(
            f"ZIP member {shown} is incomplete: {selected.file_size} bytes "
            f"expected, {size} received",
            error_type=ErrorType.INVALID_DATA,
            reason="zip_member_incomplete",
            details={"expected_bytes": selected.file_size, "received_bytes": size},
        )
    return digest.hexdigest()


def _zip_name(name: str) -> bool:
    return PurePath(name).suffix.lower() == ".zip"
