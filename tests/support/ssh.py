"""Local SSH servers (paramiko): an SFTP server over a folder, and a jump host.

They run in threads of the test process, on localhost, and accept one user
with one key, so a page or a test connects as it would to a real server.
"""

from __future__ import annotations

import contextlib
import os
import socket
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import paramiko  # type: ignore[import-untyped]

# paramiko's answers to a sign-in or a channel request, typed.
_SIGNED_IN: int = paramiko.AUTH_SUCCESSFUL
_REFUSED: int = paramiko.AUTH_FAILED
_OPENED: int = paramiko.OPEN_SUCCEEDED
_PROHIBITED: int = paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
_UNREACHABLE: int = paramiko.OPEN_FAILED_CONNECT_FAILED


class _Handle(paramiko.SFTPHandle):  # type: ignore[misc]
    """An open file of the served folder."""

    def stat(self) -> Any:
        return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))


class _Folder(paramiko.SFTPServerInterface):  # type: ignore[misc]
    """Serves a local folder, read-only: server paths start at its root."""

    def __init__(self, server: Any, root: Path) -> None:
        super().__init__(server)
        self._root = root

    def _local(self, path: str) -> Path:
        return self._root / os.path.normpath("/" + path).lstrip("/")

    def canonicalize(self, path: str) -> str:
        return os.path.normpath("/" + path)

    def list_folder(self, path: str) -> Any:
        try:
            folder = self._local(path)
            entries = []
            for name in sorted(os.listdir(folder)):
                attributes = paramiko.SFTPAttributes.from_stat(os.stat(folder / name))
                attributes.filename = name
                entries.append(attributes)
            return entries
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    def stat(self, path: str) -> Any:
        try:
            return paramiko.SFTPAttributes.from_stat(os.stat(self._local(path)))
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    lstat = stat

    def open(self, path: str, flags: int, attr: Any) -> Any:
        if flags & (os.O_WRONLY | os.O_RDWR):
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            handle = _Handle(flags)
            handle.readfile = open(self._local(path), "rb")  # noqa: SIM115
            handle.filename = str(self._local(path))
            return handle
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)


class _Session(paramiko.ServerInterface):  # type: ignore[misc]
    """Lets in one user with one key, and forwards to the named servers."""

    def __init__(
        self, user: str, key: paramiko.PKey, forwards: Mapping[str, int]
    ) -> None:
        self._user = user
        self._key = key
        self._forwards = forwards
        self.destinations: dict[int, tuple[str, int]] = {}

    def get_allowed_auths(self, username: str) -> str:
        return "publickey"

    def check_auth_publickey(self, username: str, key: Any) -> int:
        if username == self._user and key == self._key:
            return _SIGNED_IN
        return _REFUSED

    def check_channel_request(self, kind: str, chanid: int) -> int:
        if kind == "session":
            return _OPENED
        return _PROHIBITED

    def check_channel_direct_tcpip_request(
        self, chanid: int, origin: tuple[str, int], destination: tuple[str, int]
    ) -> int:
        host, port = destination
        if port == 22 and host in self._forwards:
            self.destinations[chanid] = ("127.0.0.1", self._forwards[host])
            return _OPENED
        return _UNREACHABLE


def _pipe(source: Any, target: Any) -> None:
    """Copies bytes from one end to the other until either closes."""
    with contextlib.suppress(OSError, EOFError):
        while data := source.recv(32768):
            target.sendall(data)
    with contextlib.suppress(OSError, EOFError):
        target.close()


class LocalSshServer:
    """An SSH server on localhost: SFTP over a folder, or a jump host.

    Attributes:
        port: The port it listens on.
        host_key: The server's own key, for a ``known_hosts`` file.
    """

    def __init__(
        self,
        *,
        user: str,
        user_key: paramiko.PKey,
        root: Path | None = None,
        forwards: Mapping[str, int] | None = None,
        port: int = 0,
    ) -> None:
        """Starts the server.

        Args:
            user: The one user it lets in.
            user_key: The public key that user must sign in with.
            root: The folder it serves over SFTP, or None for no SFTP.
            forwards: For a jump host, the port on localhost of each server
                name it reaches, at port 22.
            port: The port to listen on, or 0 for a free one.
        """
        self._user = user
        self._user_key = user_key
        self._root = root
        self._forwards = dict(forwards or {})
        self.host_key = paramiko.ECDSAKey.generate()
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", port))
        self._listener.listen()
        self.port = self._listener.getsockname()[1]
        self._transports: list[Any] = []
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def _accept(self) -> None:
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(
                target=self._serve, args=(connection,), daemon=True
            ).start()

    def _serve(self, connection: socket.socket) -> None:
        transport = paramiko.Transport(connection)
        self._transports.append(transport)
        transport.add_server_key(self.host_key)
        if self._root is not None:
            transport.set_subsystem_handler(
                "sftp", paramiko.SFTPServer, _Folder, root=self._root
            )
        session = _Session(self._user, self._user_key, self._forwards)
        try:
            transport.start_server(server=session)
        except (paramiko.SSHException, EOFError, OSError):
            return
        while transport.is_active():
            channel = transport.accept(timeout=1)
            if channel is None:
                continue
            destination = session.destinations.pop(channel.get_id(), None)
            if destination is None:
                continue
            onward = socket.create_connection(destination)
            for source, target in ((channel, onward), (onward, channel)):
                threading.Thread(
                    target=_pipe, args=(source, target), daemon=True
                ).start()

    def stop(self) -> None:
        """Stops listening and closes every connection."""
        self._listener.close()
        for transport in self._transports:
            transport.close()
