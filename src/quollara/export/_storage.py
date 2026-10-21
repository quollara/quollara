"""Where destinations write: local paths and object storage, through pyarrow."""

from __future__ import annotations

import os
import posixpath
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit, urlunsplit

import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq

_SCHEMES = ("file", "s3", "gs", "gcs", "abfs", "abfss", "hdfs")


@dataclass(frozen=True)
class Target:
    """A place to write, resolved to a filesystem only when it is used.

    Attributes:
        location: An absolute local path or a URI, or, with ``filesystem``, a
            path within that filesystem.
        filesystem: A configured filesystem, or None to choose one from the
            location's scheme.
    """

    location: str
    filesystem: pafs.FileSystem | None = None

    @classmethod
    def of(
        cls, location: str | os.PathLike[str], filesystem: pafs.FileSystem | None
    ) -> Target:
        """Describes a place to write, contacting nothing.

        Raises:
            ValueError: If the location's scheme is not one pyarrow writes to.
        """
        text = os.fspath(location)
        if filesystem is not None:
            return cls(text, filesystem)
        if "://" not in text:
            return cls(str(Path(text).expanduser().absolute()))
        scheme = text.split("://", 1)[0]
        if scheme.lower() not in _SCHEMES:
            raise ValueError(
                f"cannot write to {scheme}:// locations; use a local path, an "
                "s3://, gs://, or abfs:// URI, or pass filesystem="
            )
        return cls(text)

    @property
    def shown(self) -> str:
        """The location as results record it, without a password or query."""
        if self.filesystem is not None:
            kind = self.filesystem.type_name
            return self.location if kind == "local" else f"{kind}://{self.location}"
        if "://" not in self.location:
            return self.location
        parts = urlsplit(self.location)
        host = parts.netloc.rpartition("@")[2]
        netloc = f"{parts.username}:***@{host}" if parts.password else parts.netloc
        return urlunsplit(parts._replace(netloc=netloc, query="", fragment=""))

    @property
    def name(self) -> str:
        """The last segment of the location's path."""
        if self.filesystem is None and "://" in self.location:
            return PurePosixPath(urlsplit(self.location).path).name
        return PurePosixPath(self.location.replace("\\", "/")).name

    def resolve(self) -> tuple[pafs.FileSystem, str]:
        """Returns the filesystem and the path within it.

        Raises:
            pyarrow.ArrowException: If a URI cannot be resolved.
        """
        if self.filesystem is not None:
            return self.filesystem, self.location
        if "://" in self.location:
            return pafs.FileSystem.from_uri(self.location)
        return pafs.LocalFileSystem(), self.location


def is_local(filesystem: pafs.FileSystem) -> bool:
    """Reports whether a filesystem is the local one."""
    return filesystem.type_name == "local"


def write_file(filesystem: pafs.FileSystem, path: str, table: pa.Table) -> None:
    """Writes one Parquet file, replacing any file at ``path`` all at once.

    Raises:
        OSError: If the file cannot be written.
        pyarrow.ArrowException: If the table cannot be written as Parquet.
    """

    def write(target: str) -> None:
        pq.write_table(table, target, filesystem=filesystem)

    write_atomically(filesystem, path, write)


def write_atomically(
    filesystem: pafs.FileSystem, path: str, write: Callable[[str], None]
) -> None:
    """Writes a file with ``write``, replacing any file at ``path`` all at once.

    Locally, the file is written beside the target, then renamed over it.
    An object store makes an object visible only once it is complete, so
    there it is written in place.

    Args:
        filesystem: Where to write.
        path: The file's path within ``filesystem``.
        write: Writes the file at the path it is given.

    Raises:
        OSError: If the file cannot be written.
        pyarrow.ArrowException: If ``write`` fails in Arrow.
    """
    if not is_local(filesystem):
        write(path)
        return
    filesystem.create_dir(os.path.dirname(path), recursive=True)
    temporary = f"{path}.{uuid.uuid4().hex}.tmp"
    try:
        write(temporary)
        _replace(filesystem, temporary, path)
    except BaseException:
        if filesystem.get_file_info(temporary).type != pafs.FileType.NotFound:
            filesystem.delete_file(temporary)
        raise


def join(path: str, *segments: str) -> str:
    """Joins path segments with ``/``, as pyarrow's filesystems expect."""
    return posixpath.join(path.rstrip("/"), *segments)


def _replace(filesystem: pafs.FileSystem, source: str, target: str) -> None:
    # A rename replaces the target in one step on a local filesystem.
    filesystem.move(source, target)
