"""An SFTP client over a local folder, for the SFTP store without a server."""

from __future__ import annotations

import io
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any


class _RemoteFile(io.FileIO):
    """A file opened on the server; prefetching changes nothing locally."""

    def prefetch(self, file_size: int | None = None) -> None:
        pass


class LocalSftp:
    """The calls of ``paramiko.SFTPClient`` the store makes, on a local folder.

    Server paths are from ``root``: ``/outbound/a.csv`` is
    ``root/outbound/a.csv``. It counts the connections made, and whether it
    was closed.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.closed = False
        self.opened: list[str] = []

    def _local(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def stat(self, path: str) -> os.stat_result:
        return os.stat(self._local(path))

    def listdir_attr(self, path: str) -> list[Any]:
        entries = []
        for entry in os.scandir(self._local(path)):
            found = entry.stat()
            entries.append(
                SimpleNamespace(
                    filename=entry.name,
                    st_mode=found.st_mode,
                    st_size=found.st_size,
                    st_mtime=int(found.st_mtime),
                )
            )
        return entries

    def open(self, path: str, mode: str = "r") -> _RemoteFile:
        assert mode == "rb"
        self.opened.append(path)
        return _RemoteFile(self._local(path), "r")

    def get_channel(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class Connections:
    """A ``connect`` function for ``sftp_filesystem`` that counts its calls."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.made = 0

    def __call__(self) -> Any:
        self.made += 1
        if isinstance(self.client, BaseException):
            raise self.client
        return self.client
