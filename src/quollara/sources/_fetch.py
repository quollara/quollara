"""Fetching a file's bytes into a verified, fingerprinted local copy.

Every file a source reads, local, at an http(s) URL, or in a store
(``s3://``, ``gs://``, ``sftp://``; see :mod:`quollara.sources.stores`), is
first copied into a temporary directory. The
bytes are hashed while they are copied, and the copy is checked for
completeness; local and stored files are also checked for a change in size
or modification time. Formats then parse the copy, which nothing else can
change, and the copy is deleted afterwards. A complete HTTP download does
not establish the publisher's transaction boundary.

A store is reached through ``pyarrow.fs``, by the adapter that serves its
scheme. Credentials come from the platform's own chain (the AWS chain,
Google Application Default Credentials, the SSH agent and keys), or from a
filesystem the caller configured; Quollara takes no keys of its own, and
records none.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

import httpx
import pyarrow.fs as pafs

from quollara._version import __version__
from quollara.core.delivery import Looked
from quollara.core.errors import DatasetNotFoundError, ErrorType, SourceError
from quollara.core.result import SourceFile
from quollara.sources.stores import Store, StoreFailure


@dataclass(frozen=True, slots=True, eq=False)
class Stored:
    """A file in a store, such as ``s3://bucket/key``.

    Attributes:
        uri: The file's URI, as given.
        filesystem: The filesystem the caller configured, or None to reach
            the store through its URI, with the platform's credentials.
    """

    uri: str
    filesystem: pafs.FileSystem | None = None


type Location = Path | str | Stored
"""An absolute local path, an ``http://`` or ``https://`` URL, or a file in
a store."""

_CHUNK_SIZE = 1024 * 1024
_TIMEOUT = httpx.Timeout(30.0)
_HEADERS = {"User-Agent": f"quollara/{__version__}"}


def location_of(
    location: str | os.PathLike[str], filesystem: pafs.FileSystem | None = None
) -> Location:
    """Normalizes a file source's location without reading it or connecting.

    Args:
        location: A local path, an http(s) URL, or the URI of a file in a
            store, such as ``s3://bucket/key``.
        filesystem: A ``pyarrow.fs.FileSystem`` the caller configured, for a
            store's URI only.

    Raises:
        ValueError: If the URL uses an unsupported scheme, or a filesystem is
            given for a location that is not in object storage.
        TypeError: If ``filesystem`` is not a ``pyarrow.fs.FileSystem``.
    """
    text = os.fspath(location)
    if filesystem is not None and not isinstance(filesystem, pafs.FileSystem):
        raise TypeError(
            f"filesystem must be a pyarrow.fs.FileSystem, got "
            f"{type(filesystem).__name__}"
        )
    scheme = text.split("://", 1)[0].lower() if "://" in text else None
    store = None if scheme is None else Store.serving(scheme)
    if store is not None:
        store.check(text)
        return Stored(text, filesystem)
    if filesystem is not None:
        raise ValueError(f"filesystem= is for a store's URI only: {_known()}")
    if scheme is None:
        return Path(text).expanduser().absolute()
    if scheme in ("http", "https"):
        return text
    raise ValueError(
        f"cannot read {scheme}:// locations; use a local path, an http(s) URL, "
        f"or a store's URI: {_known()}"
    )


def _known() -> str:
    return ", ".join(Store.known())


@dataclass(frozen=True, slots=True)
class Fetched:
    """A verified local copy of a file.

    Attributes:
        path: The temporary copy, deleted when the fetch ends.
        sha256: The SHA-256 digest of the copied bytes.
        size: How many bytes were copied.
        modified_at: When the source says the file last changed, if it says.
        copied_at: When the complete copy was ready, before parsing, in UTC.
    """

    path: Path
    sha256: str
    size: int
    modified_at: datetime | None
    copied_at: datetime


@contextmanager
def fetched(location: Location) -> Generator[Fetched]:
    """Copies a file into a temporary directory, verifying the copy.

    Args:
        location: An absolute local path, or an http(s) URL.

    Yields:
        The verified copy, valid until the context exits.

    Raises:
        SourceError: If the file cannot be read, is incomplete, or changes
            while it is read.
    """
    with tempfile.TemporaryDirectory(prefix="quollara-") as directory:
        target = Path(directory) / (file_name(location) or "data")
        if isinstance(location, Path):
            yield _copy_local(location, target)
        elif isinstance(location, Stored):
            yield _copy_stored(location, target)
        else:
            yield _download(location, target)


def described(location: Location) -> str:
    """Returns a location as results record it: a path, or a URL without secrets.

    A URL's password is masked, and its query and fragment are left out: a
    presigned URL's signature is in its query, and records are kept and
    shared.

    Args:
        location: An absolute local path, or an http(s) URL.
    """
    if isinstance(location, Path):
        return str(location)
    if isinstance(location, Stored):
        location = location.uri
    parts = urlsplit(location)._replace(query="", fragment="")
    if parts.password is not None:
        host = parts.netloc.rpartition("@")[2]
        parts = parts._replace(netloc=f"{parts.username}:***@{host}")
    return urlunsplit(parts)


def look(location: Location) -> Looked:
    """Looks for a file without reading its contents.

    A local file is looked for with ``stat``; a URL with a ``HEAD`` request.
    A server that does not answer ``HEAD`` is asked with ``GET``, and the
    connection is closed once its headers arrive, so the body is never
    downloaded.

    Args:
        location: An absolute local path, or an http(s) URL.

    Returns:
        The file with its size and modification time, or why it is not there.

    Raises:
        SourceError: If it could not look, such as for a permission or a
            network failure.
    """
    shown = described(location)
    if isinstance(location, Stored):
        return _look_stored(location)
    if isinstance(location, Path):
        try:
            stat = _stat(location)
        except FileNotFoundError:
            return Looked(shown, missing=f"no file {shown}", reason="file_missing")
        except OSError as exc:
            raise SourceError(f"{shown}: {exc.strerror or type(exc).__name__}") from exc
        if not location.is_file():
            return Looked(
                shown, missing=f"{shown} is not a file", reason="path_not_file"
            )
        modified_at = datetime.fromtimestamp(stat.st_mtime_ns / 1e9, UTC)
        return Looked(shown, (SourceFile(shown, stat.st_size, modified_at),))
    try:
        response = httpx.head(
            location, headers=_HEADERS, follow_redirects=True, timeout=_TIMEOUT
        )
        # The server does not answer HEAD.
        if response.status_code in (405, 501):
            response = _headers_only(location)
    except httpx.HTTPError as exc:
        raise _unreachable(f"{shown}: could not reach the server", exc) from exc
    if response.status_code in (404, 410):
        return Looked(
            shown,
            missing=f"no file {shown} (HTTP {response.status_code})",
            reason="file_missing",
        )
    if not response.is_success:
        raise http_error(
            f"{shown}: HTTP {response.status_code} {response.reason_phrase}",
            response.status_code,
        )
    length = response.headers.get("Content-Length", "")
    size = int(length) if length.isdigit() else None
    return Looked(shown, (SourceFile(shown, size, _last_modified(response)),))


def file_name(location: Location) -> str:
    """Returns the last segment of a path or of a URL's path, without a query.

    Args:
        location: An absolute local path, or an http(s) URL.
    """
    if isinstance(location, Path):
        return location.name
    if isinstance(location, Stored):
        location = location.uri
    return PurePosixPath(unquote(urlsplit(location).path)).name


def store_of(location: Stored) -> tuple[pafs.FileSystem, str]:
    """Returns the filesystem that holds a stored file, and its path there.

    With no filesystem from the caller, the store is reached through the URI,
    with the platform's credentials; this can connect, as to find a bucket's
    region.

    Raises:
        SourceError: If the store cannot be reached.
    """
    store = Store.serving(location.uri.split("://", 1)[0])
    assert store is not None  # location_of made it
    if location.filesystem is not None:
        return location.filesystem, store.path(location.uri)
    try:
        filesystem, path = store.reach(location.uri)
    except (OSError, ValueError) as exc:
        raise store_error(
            f"{described(location)}: could not reach the store", exc
        ) from exc
    return filesystem, path


def store_error(failed: str, error: BaseException) -> SourceError:
    """Returns the error for a store's failure, typed by what it says.

    The store's message can name buckets and keys, so only its class is
    said, unless the store said it in its own words; the run logs the error
    itself.
    """
    if isinstance(error, StoreFailure):
        return SourceError(
            f"{failed}: {error}", error_type=error.error_type, helps=error.helps
        )
    error_type = next(
        (meaning for kind, meaning in _STORE_CLASSES if isinstance(error, kind)),
        None,
    )
    if error_type is None:
        said = str(error).upper()
        error_type = ErrorType.UNKNOWN
        for words, meaning in _STORE_MEANINGS:
            if any(word in said for word in words):
                error_type = meaning
                break
    return SourceError(f"{failed} ({type(error).__name__})", error_type=error_type)


# A store's failures typed by class first, as SFTP's are; then by the words
# Arrow's cloud filesystems use.
_STORE_CLASSES: tuple[tuple[type[BaseException], ErrorType], ...] = (
    (PermissionError, ErrorType.PERMISSION_DENIED),
    (TimeoutError, ErrorType.TIMED_OUT),
    (ConnectionError, ErrorType.UNAVAILABLE),
    (FileNotFoundError, ErrorType.NOT_FOUND),
)


_STORE_MEANINGS = (
    (
        ("ACCESS_DENIED", "PERMISSION_DENIED", "FORBIDDEN", "UNAUTHENTICATED"),
        ErrorType.PERMISSION_DENIED,
    ),
    (("TIMEOUT", "TIMED OUT", "DEADLINE_EXCEEDED"), ErrorType.TIMED_OUT),
    (
        ("NETWORK_CONNECTION", "COULD NOT CONNECT", "UNAVAILABLE", "CONNECTION"),
        ErrorType.UNAVAILABLE,
    ),
    (("NO_SUCH_BUCKET", "NOT_FOUND", "NOT FOUND"), ErrorType.NOT_FOUND),
    (("SLOW_DOWN", "THROTTL", "RESOURCE_EXHAUSTED"), ErrorType.LIMIT_EXCEEDED),
)


def stored_file(location: str, info: Any) -> SourceFile:
    """Returns what a store says about one of its files."""
    mtime = info.mtime
    modified_at = None if mtime is None else mtime.astimezone(UTC)
    return SourceFile(location, info.size, modified_at)


def _look_stored(location: Stored) -> Looked:
    shown = described(location)
    filesystem, path = store_of(location)
    try:
        info = filesystem.get_file_info(path)
    except OSError as exc:
        raise store_error(f"{shown}: could not look", exc) from exc
    if info.type == pafs.FileType.NotFound:
        return Looked(shown, missing=f"no file {shown}", reason="file_missing")
    if info.type != pafs.FileType.File:
        return Looked(shown, missing=f"{shown} is not a file", reason="path_not_file")
    return Looked(shown, (stored_file(shown, info),))


def _copy_stored(location: Stored, target: Path) -> Fetched:
    shown = described(location)
    filesystem, path = store_of(location)
    try:
        before = filesystem.get_file_info(path)
        if before.type == pafs.FileType.NotFound:
            raise DatasetNotFoundError(f"no file {shown}", reason="file_missing")
        if before.type != pafs.FileType.File:
            raise SourceError(f"{shown} is not a file", error_type=ErrorType.NOT_FOUND)
        with filesystem.open_input_stream(path) as reader:
            chunks = iter(partial(reader.read, _CHUNK_SIZE), b"")
            digest, copied = _store(chunks, target)
        after = filesystem.get_file_info(path)
    except OSError as exc:
        raise store_error(f"{shown}: could not read", exc) from exc
    # A file replaced while it is copied would give a torn snapshot.
    if (before.size, before.mtime) != (
        after.size,
        after.mtime,
    ) or copied != before.size:
        raise SourceError(
            f"{shown}: the file changed while it was read",
            error_type=ErrorType.UNAVAILABLE,
            helps="Run again once it is complete.",
        )
    found = stored_file(shown, before)
    return Fetched(target, digest, copied, found.modified_at, datetime.now(UTC))


def get(url: str, params: Mapping[str, str]) -> httpx.Response:
    """Sends a GET request, such as an API call, with the downloads' settings.

    Args:
        url: An http(s) URL.
        params: Query parameters.

    Returns:
        The response, whatever its status.

    Raises:
        SourceError: If the server cannot be reached or does not answer in
            time.
    """
    try:
        return httpx.get(
            url,
            params=params,
            headers=_HEADERS,
            follow_redirects=True,
            timeout=_TIMEOUT,
        )
    except httpx.HTTPError as exc:
        shown = described(url)
        raise _unreachable(f"{shown}: could not reach the server", exc) from exc


def _copy_local(source: Path, target: Path) -> Fetched:
    try:
        before = _stat(source)
        with source.open("rb") as reader:
            chunks = iter(partial(reader.read, _CHUNK_SIZE), b"")
            digest, copied = _store(chunks, target)
        after = _stat(source)
    except FileNotFoundError as exc:
        raise DatasetNotFoundError(f"no file {source}", reason="file_missing") from exc
    except OSError as exc:
        raise SourceError(f"{source}: {exc.strerror or type(exc).__name__}") from exc
    # A file being written while it is copied would give a torn snapshot.
    changed = (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
    if changed or copied != before.st_size:
        raise SourceError(
            f"{source}: the file changed while it was read",
            error_type=ErrorType.UNAVAILABLE,
            helps="Run again once it is complete.",
        )
    modified_at = datetime.fromtimestamp(before.st_mtime_ns / 1e9, UTC)
    return Fetched(target, digest, copied, modified_at, datetime.now(UTC))


def _download(url: str, target: Path) -> Fetched:
    shown = described(url)
    try:
        with httpx.stream(
            "GET", url, headers=_HEADERS, follow_redirects=True, timeout=_TIMEOUT
        ) as response:
            if response.status_code in (404, 410):
                raise DatasetNotFoundError(
                    f"no file {shown} (HTTP {response.status_code})",
                    details={"http_status": response.status_code},
                    reason="file_missing",
                )
            if not response.is_success:
                raise http_error(
                    f"{shown}: HTTP {response.status_code} {response.reason_phrase}",
                    response.status_code,
                )
            try:
                digest, copied = _store(response.iter_bytes(_CHUNK_SIZE), target)
            except httpx.RemoteProtocolError:
                # The server closed the connection early. Say how much arrived
                # when the server said how much to expect.
                _require_complete(shown, response)
                raise
            _require_complete(shown, response)
            modified_at = _last_modified(response)
            return Fetched(target, digest, copied, modified_at, datetime.now(UTC))
    except httpx.HTTPError as exc:
        raise _unreachable(f"{shown}: could not download", exc) from exc


def _require_complete(shown: str, response: httpx.Response) -> None:
    # Content-Length counts the bytes on the wire, as num_bytes_downloaded
    # does, even when the body is compressed.
    expected = response.headers.get("Content-Length", "")
    received = response.num_bytes_downloaded
    if expected.isdigit() and int(expected) != received:
        raise SourceError(
            f"{shown}: download incomplete: {expected} bytes expected, "
            f"{received} received",
            error_type=ErrorType.UNAVAILABLE,
        )


def http_error(
    message: str,
    status: int,
    *,
    engine_code: str | None = None,
    helps: str | None = None,
) -> SourceError:
    """Returns the error for an HTTP response that is not a success.

    Args:
        message: What failed, in Quollara's words.
        status: The response's HTTP status.
        engine_code: The service's own code for the error, if it gave one.
        helps: What helps, if the caller knows better than the status.

    Returns:
        A ``SourceError`` whose type follows the status, which it records in
        its details as ``http_status``.
    """
    return SourceError(
        message,
        error_type=_HTTP_TYPES.get(status, ErrorType.UNKNOWN),
        engine_code=engine_code,
        details={"http_status": status},
        helps=helps,
    )


_HTTP_TYPES = {
    401: ErrorType.PERMISSION_DENIED,
    403: ErrorType.PERMISSION_DENIED,
    407: ErrorType.PERMISSION_DENIED,
    404: ErrorType.NOT_FOUND,
    410: ErrorType.NOT_FOUND,
    408: ErrorType.TIMED_OUT,
    504: ErrorType.TIMED_OUT,
    429: ErrorType.LIMIT_EXCEEDED,
    500: ErrorType.UNAVAILABLE,
    502: ErrorType.UNAVAILABLE,
    503: ErrorType.UNAVAILABLE,
}


def _unreachable(failed: str, error: httpx.HTTPError) -> SourceError:
    # httpx's message can name hosts, paths and the operating system's
    # words; only its class is said, and the run logs the error itself.
    if isinstance(error, httpx.TimeoutException):
        error_type = ErrorType.TIMED_OUT
    elif isinstance(error, httpx.NetworkError | httpx.RemoteProtocolError):
        error_type = ErrorType.UNAVAILABLE
    else:
        error_type = ErrorType.UNKNOWN
    return SourceError(f"{failed} ({type(error).__name__})", error_type=error_type)


def _headers_only(url: str) -> httpx.Response:
    """Asks for a file with ``GET``, and closes the connection after its headers.

    Raises:
        httpx.HTTPError: If the server cannot be reached.
    """
    with httpx.stream(
        "GET", url, headers=_HEADERS, follow_redirects=True, timeout=_TIMEOUT
    ) as response:
        return response


def _last_modified(response: httpx.Response) -> datetime | None:
    value = response.headers.get("Last-Modified")
    if value is None:
        return None
    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return moment.astimezone(UTC) if moment.utcoffset() is not None else None


def _store(chunks: Iterable[bytes], target: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with target.open("wb") as writer:
        for chunk in chunks:
            digest.update(chunk)
            writer.write(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _stat(path: Path) -> os.stat_result:
    return path.stat()
