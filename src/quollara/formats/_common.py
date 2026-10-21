"""Checks shared by readers of uncompressed payloads."""

from pathlib import Path

from quollara.core.errors import SourceError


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
        raise SourceError(f"could not read the payload: {exc}") from exc
    if compressed:
        raise SourceError(
            "the file is gzip-compressed; gzip is not supported yet, "
            "so decompress it first"
        )
