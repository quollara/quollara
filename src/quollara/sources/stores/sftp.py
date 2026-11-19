"""Files on SFTP servers, at ``sftp://[user@]host[:port]/path``.

The server is read through paramiko, as a ``pyarrow.fs.PyFileSystem``, so
looking, listing and copying go the same way as for any other store. Only
reading is supported.
"""

from __future__ import annotations

import stat
import weakref
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, ClassVar, NoReturn
from urllib.parse import unquote, urlsplit

import pyarrow as pa
import pyarrow.fs as pafs

from quollara.core.errors import ErrorType
from quollara.sources._extras import require
from quollara.sources.stores._store import Store, StoreFailure

_TIMEOUT = 30.0


class Sftp(Store):
    """An SFTP server.

    The platform's SSH setup is used, as ``ssh`` uses it: the SSH agent and
    the keys in ``~/.ssh``, the user in the URI or the login name, and the
    host keys in ``~/.ssh/known_hosts``. A server whose key is not there is
    refused, never trusted on first use. A path is from the server's root,
    as ``sftp://host/outbound/prices.csv`` names ``/outbound/prices.csv``.
    For anything else, such as a key file or another ``known_hosts``, pass
    ``filesystem=sftp_filesystem(connect)``.
    """

    schemes: ClassVar[tuple[str, ...]] = ("sftp",)
    title: ClassVar[str] = "SFTP"

    def check(self, uri: str) -> None:
        """Checks the URI names a host and a path, and no password.

        Raises:
            ValueError: If it does not.
        """
        parts = urlsplit(uri)
        if not parts.hostname or parts.path in ("", "/"):
            raise ValueError("sftp:// needs a host and a path, as sftp://host/path")
        if parts.password is not None:
            raise ValueError(
                "an sftp:// location must not hold a password, since records keep "
                "locations; use an SSH key, or filesystem=sftp_filesystem(...)"
            )

    def path(self, uri: str) -> str:
        """Returns the path on the server, from its root."""
        return unquote(urlsplit(uri).path)

    def reach(self, uri: str) -> tuple[pafs.FileSystem, str]:
        """Connects with the platform's SSH setup, when first used.

        Raises:
            MissingDependencyError: If ``quollara[sftp]`` is not installed.
        """
        require("paramiko", "sftp", "SFTP locations")
        parts = urlsplit(uri)
        host = parts.hostname
        assert host is not None  # checked
        port, user = parts.port or 22, parts.username

        def connect() -> Any:
            return _connect(host, port, None if user is None else unquote(user))

        return sftp_filesystem(connect), self.path(uri)


def sftp_filesystem(connect: Callable[[], Any]) -> pafs.FileSystem:
    """Returns a read-only filesystem over an SFTP connection you make.

    Use it as ``filesystem=`` of a ``File`` or ``Folder`` at an ``sftp://``
    location when the platform's SSH setup is not how to connect, as with a
    key file, another ``known_hosts`` or a jump host::

        def connect():
            client = paramiko.SSHClient()
            client.load_host_keys("/etc/quollara/known_hosts")
            client.connect("sftp.vendor.example", username="acme",
                           key_filename="/secrets/vendor_key")
            return client.open_sftp()

        qa.sources.File("sftp://sftp.vendor.example/outbound/prices.csv",
                        filesystem=sftp_filesystem(connect))

    Args:
        connect: Returns a connected ``paramiko.SFTPClient``. It is called
            once, when the filesystem is first used; the connection is then
            Quollara's, and closed when the filesystem is no longer used.

    Raises:
        TypeError: If ``connect`` is not callable.
    """
    if not callable(connect):
        raise TypeError("connect must return a connected paramiko.SFTPClient")
    return pafs.PyFileSystem(_SftpHandler(connect))


def _connect(host: str, port: int, user: str | None) -> Any:
    """Connects as ``ssh`` would, refusing a host whose key is not known."""
    import paramiko  # type: ignore[import-untyped]

    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    try:
        client.connect(
            host,
            port=port,
            username=user,
            allow_agent=True,
            look_for_keys=True,
            timeout=_TIMEOUT,
            banner_timeout=_TIMEOUT,
            auth_timeout=_TIMEOUT,
        )
        return client.open_sftp()
    except BaseException:
        client.close()
        raise


class _SftpHandler(pafs.FileSystemHandler):
    """Reads an SFTP server for Arrow, connecting when first used."""

    def __init__(self, connect: Callable[[], Any]) -> None:
        self._connect = connect
        # Held apart from the handler, so the finalizer can close it.
        self._held: dict[str, Any] = {}
        weakref.finalize(self, _close, self._held)

    def __eq__(self, other: object) -> bool:
        return self is other

    def __hash__(self) -> int:
        return id(self)

    def _client(self) -> Any:
        if "sftp" not in self._held:
            try:
                self._held["sftp"] = self._connect()
            except OSError:
                raise
            except Exception as exc:
                raise _failure(exc) from exc
        return self._held["sftp"]

    def get_type_name(self) -> str:
        return "sftp"

    def normalize_path(self, path: str) -> str:
        return path

    def get_file_info(self, paths: str | list[str]) -> list[pafs.FileInfo]:
        client = self._client()
        infos = []
        for path in [paths] if isinstance(paths, str) else paths:
            try:
                attributes = _ssh(client.stat, path)
            except FileNotFoundError:
                infos.append(pafs.FileInfo(path, pafs.FileType.NotFound))
                continue
            infos.append(_info(path, attributes))
        return infos

    def get_file_info_selector(
        self, selector: pafs.FileSelector
    ) -> list[pafs.FileInfo]:
        client = self._client()
        base = selector.base_dir.rstrip("/") or "/"
        infos: list[pafs.FileInfo] = []
        pending = [base]
        while pending:
            folder = pending.pop()
            try:
                entries = _ssh(client.listdir_attr, folder)
            except FileNotFoundError:
                if folder == base and selector.allow_not_found:
                    return []
                raise
            for entry in entries:
                path = f"{folder.rstrip('/')}/{entry.filename}"
                info = _info(path, entry)
                infos.append(info)
                if selector.recursive and info.type == pafs.FileType.Directory:
                    pending.append(path)
        return infos

    def open_input_stream(self, path: str) -> pa.NativeFile:
        return self.open_input_file(path)

    def open_input_file(self, path: str) -> pa.NativeFile:
        handle = _ssh(self._client().open, path, "rb")
        # Asks for the whole file at once, as reading block by block waits
        # on the network for each.
        handle.prefetch()
        return pa.PythonFile(handle, mode="r")

    def create_dir(self, path: str, recursive: bool) -> NoReturn:
        _read_only()

    def delete_dir(self, path: str) -> NoReturn:
        _read_only()

    def delete_dir_contents(self, path: str, missing_dir_ok: bool = False) -> NoReturn:
        _read_only()

    def delete_root_dir_contents(self) -> NoReturn:
        _read_only()

    def delete_file(self, path: str) -> NoReturn:
        _read_only()

    def move(self, src: str, dest: str) -> NoReturn:
        _read_only()

    def copy_file(self, src: str, dest: str) -> NoReturn:
        _read_only()

    def open_output_stream(self, path: str, metadata: Any) -> NoReturn:
        _read_only()

    def open_append_stream(self, path: str, metadata: Any) -> NoReturn:
        _read_only()


def _ssh(call: Callable[..., Any], *args: Any) -> Any:
    """Calls the server, saying a lost connection as an ``OSError``."""
    try:
        return call(*args)
    except OSError:
        raise
    except Exception as exc:
        raise _failure(exc) from exc


def _info(path: str, attributes: Any) -> pafs.FileInfo:
    mode = attributes.st_mode or 0
    if stat.S_ISDIR(mode):
        kind = pafs.FileType.Directory
    elif stat.S_ISREG(mode):
        kind = pafs.FileType.File
    else:
        kind = pafs.FileType.Unknown
    mtime = attributes.st_mtime
    return pafs.FileInfo(
        path,
        kind,
        mtime=None if mtime is None else datetime.fromtimestamp(mtime, UTC),
        size=attributes.st_size if kind == pafs.FileType.File else None,
    )


def _failure(error: Exception) -> OSError:
    """Says an SSH failure as an ``OSError`` the run can type."""
    import paramiko

    if isinstance(error, paramiko.BadHostKeyException):
        return StoreFailure(
            "the server's host key is not the one in known_hosts",
            ErrorType.PERMISSION_DENIED,
            "Check that this is the right server; if its key changed, update "
            "known_hosts.",
        )
    if isinstance(error, paramiko.AuthenticationException):
        return StoreFailure(
            "SSH authentication failed",
            ErrorType.PERMISSION_DENIED,
            "Load a key the server accepts into the SSH agent or ~/.ssh, or "
            "pass filesystem=sftp_filesystem(...).",
        )
    if isinstance(error, paramiko.SSHException) and "known_hosts" in str(error):
        return StoreFailure(
            "the server's host key is not in known_hosts",
            ErrorType.PERMISSION_DENIED,
            "Add the server's key to ~/.ssh/known_hosts, after checking it, "
            "as ssh does on a first connection.",
        )
    return ConnectionError(f"the SSH connection failed ({type(error).__name__})")


def _read_only() -> NoReturn:
    raise PermissionError("an SFTP store is read only in Quollara")


def _close(held: dict[str, Any]) -> None:
    sftp = held.pop("sftp", None)
    if sftp is None:
        return
    channel = sftp.get_channel()
    transport = None if channel is None else channel.get_transport()
    sftp.close()
    if transport is not None:
        transport.close()
