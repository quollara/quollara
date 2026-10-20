"""Fetching a file's bytes into a verified, fingerprinted local copy.

Every file a source reads, local or remote, is first copied into a temporary
directory. The bytes are hashed while they are copied, and the copy is
verified: complete, and unchanged during the read. Formats then parse the
copy, which nothing else can change, and the copy is deleted afterwards.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from quollara.core.errors import SourceError

_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Fetched:
    """A verified local copy of a file.

    Attributes:
        path: The temporary copy, deleted when the fetch ends.
        sha256: The SHA-256 digest of the copied bytes.
        modified_at: When the source says the file last changed, if it says.
    """

    path: Path
    sha256: str
    modified_at: datetime | None


@contextmanager
def fetched(location: Path) -> Iterator[Fetched]:
    """Copies a file into a temporary directory, verifying the copy.

    Args:
        location: An absolute local path.

    Yields:
        The verified copy, valid until the context exits.

    Raises:
        SourceError: If the file cannot be read, or changes while it is read.
    """
    with tempfile.TemporaryDirectory(prefix="quollara-") as directory:
        yield _copy_local(location, Path(directory) / (location.name or "data"))


def _copy_local(source: Path, target: Path) -> Fetched:
    try:
        before = _stat(source)
        with source.open("rb") as reader, target.open("wb") as writer:
            digest, copied = _copy(reader, writer)
        after = _stat(source)
    except OSError as exc:
        raise SourceError(f"{source}: {exc.strerror or exc}") from exc
    # A file being written while it is copied would give a torn snapshot.
    changed = (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
    if changed or copied != before.st_size:
        raise SourceError(
            f"{source}: the file changed while it was read; run again once it is "
            "complete"
        )
    modified_at = datetime.fromtimestamp(before.st_mtime_ns / 1e9, UTC)
    return Fetched(target, digest, modified_at)


def _copy(reader: BinaryIO, writer: BinaryIO) -> tuple[str, int]:
    digest = hashlib.sha256()
    copied = 0
    while chunk := reader.read(_CHUNK_SIZE):
        digest.update(chunk)
        writer.write(chunk)
        copied += len(chunk)
    return digest.hexdigest(), copied


def _stat(path: Path) -> os.stat_result:
    return path.stat()
