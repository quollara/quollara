"""Fetching a file's bytes into a verified, fingerprinted local copy.

Every file a source reads, local or remote, is first copied into a temporary
directory. The bytes are hashed while they are copied, and the copy is
checked for completeness; local files are also checked for a change in size
or modification time. Formats then parse the copy, which nothing else can
change, and the copy is deleted afterwards. A complete HTTP download does
not establish the publisher's transaction boundary.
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
from urllib.parse import unquote, urlsplit, urlunsplit

import httpx

from quollara._version import __version__
from quollara.core.delivery import Looked
from quollara.core.errors import DatasetNotFoundError, ErrorType, SourceError
from quollara.core.result import Found

type Location = Path | str
"""An absolute local path, or an ``http://`` or ``https://`` URL."""

_CHUNK_SIZE = 1024 * 1024
_TIMEOUT = httpx.Timeout(30.0)
_HEADERS = {"User-Agent": f"quollara/{__version__}"}


def location_of(location: str | os.PathLike[str]) -> Location:
    """Normalizes a file source's path or HTTP URL without reading it.

    Raises:
        ValueError: If the URL uses an unsupported scheme.
    """
    text = os.fspath(location)
    if "://" not in text:
        return Path(text).expanduser().absolute()
    scheme = text.split("://", 1)[0]
    if scheme.lower() in ("http", "https"):
        return text
    raise ValueError(
        f"cannot read {scheme}:// locations; use a local path or an http(s) URL"
    )


@dataclass(frozen=True, slots=True)
class Fetched:
    """A verified local copy of a file.

    Attributes:
        path: The temporary copy, deleted when the fetch ends.
        sha256: The SHA-256 digest of the copied bytes.
        modified_at: When the source says the file last changed, if it says.
        copied_at: When the complete copy was ready, before parsing, in UTC.
    """

    path: Path
    sha256: str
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
    parts = urlsplit(location)._replace(query="", fragment="")
    if parts.password is not None:
        host = parts.netloc.rpartition("@")[2]
        parts = parts._replace(netloc=f"{parts.username}:***@{host}")
    return urlunsplit(parts)


def look(location: Location) -> Looked:
    """Looks for a file without reading its contents.

    A local file is looked for with ``stat``; a URL with a ``HEAD`` request.
    A server that does not answer ``HEAD`` is taken to have the file: the
    read then decides.

    Args:
        location: An absolute local path, or an http(s) URL.

    Returns:
        The file with its size and modification time, or why it is not there.

    Raises:
        SourceError: If it could not look, such as for a permission or a
            network failure.
    """
    shown = described(location)
    if isinstance(location, Path):
        try:
            stat = _stat(location)
        except FileNotFoundError:
            return Looked(shown, missing=f"no file {shown}")
        except OSError as exc:
            raise SourceError(f"{shown}: {exc.strerror or type(exc).__name__}") from exc
        if not location.is_file():
            return Looked(shown, missing=f"{shown} is not a file")
        modified_at = datetime.fromtimestamp(stat.st_mtime_ns / 1e9, UTC)
        return Looked(shown, (Found(shown, stat.st_size, modified_at),))
    try:
        response = httpx.head(
            location, headers=_HEADERS, follow_redirects=True, timeout=_TIMEOUT
        )
    except httpx.HTTPError as exc:
        raise _unreachable(f"{shown}: could not reach the server", exc) from exc
    if response.status_code in (404, 410):
        return Looked(shown, missing=f"no file {shown} (HTTP {response.status_code})")
    if response.status_code in (405, 501):
        return Looked(shown, (Found(shown),))
    if not response.is_success:
        raise http_error(
            f"{shown}: HTTP {response.status_code} {response.reason_phrase}",
            response.status_code,
        )
    length = response.headers.get("Content-Length", "")
    size = int(length) if length.isdigit() else None
    return Looked(shown, (Found(shown, size, _last_modified(response)),))


def file_name(location: Location) -> str:
    """Returns the last segment of a path or of a URL's path, without a query.

    Args:
        location: An absolute local path, or an http(s) URL.
    """
    if isinstance(location, Path):
        return location.name
    return PurePosixPath(unquote(urlsplit(location).path)).name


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
        raise DatasetNotFoundError(f"no file {source}") from exc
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
    return Fetched(target, digest, modified_at, datetime.now(UTC))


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
                )
            if not response.is_success:
                raise http_error(
                    f"{shown}: HTTP {response.status_code} {response.reason_phrase}",
                    response.status_code,
                )
            try:
                digest, _ = _store(response.iter_bytes(_CHUNK_SIZE), target)
            except httpx.RemoteProtocolError:
                # The server closed the connection early. Say how much arrived
                # when the server said how much to expect.
                _require_complete(shown, response)
                raise
            _require_complete(shown, response)
            return Fetched(target, digest, _last_modified(response), datetime.now(UTC))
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
