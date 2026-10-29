"""Checks shared by readers of uncompressed payloads."""

from pathlib import Path

from quollara.core.errors import ErrorType, SourceError


def reject_gzip_content(path: Path) -> None:
    """Rejects gzip bytes even when their filename hides the compression.

    Args:
        path: The payload to inspect without modifying it.

    Raises:
        SourceError: If the bytes have a gzip signature or cannot be opened.
    """
    try:
        with path.open("rb") as file:
            compressed = file.read(2) == b"\x1f\x8b"
    except OSError as exc:
        raise SourceError(
            f"could not read the payload: {exc.strerror or type(exc).__name__}"
        ) from exc
    if compressed:
        raise SourceError(
            "the file is gzip-compressed, which is not supported yet",
            error_type=ErrorType.NOT_SUPPORTED,
            helps="Decompress it first.",
        )
