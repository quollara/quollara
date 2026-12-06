"""Archives, and readers that open compressed bytes themselves, for source tests."""

import gzip
import io
import zipfile
from datetime import datetime
from pathlib import Path

import pyarrow.csv as pacsv

from quollara.core.format import ReadResult


def archive_bytes(
    members: dict[str, bytes], packed_at: datetime | None = None
) -> bytes:
    """Zips the members, each stamped with when they were packed.

    Args:
        members: Each member's name and bytes.
        packed_at: The time stamped on each member; now when None. Packing
            the same members at another time gives other archive bytes.

    Returns:
        The archive's bytes.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            if packed_at is None:
                archive.writestr(name, content)
                continue
            info = zipfile.ZipInfo(name, date_time=packed_at.timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content)
    return buffer.getvalue()


class Bundle:
    """A format whose files are ZIP containers, as workbooks are.

    A bundle holds its rows in ``rows.csv``, beside other parts.
    """

    def read(self, path: Path) -> ReadResult:
        with zipfile.ZipFile(path) as bundle:
            rows = pacsv.read_csv(io.BytesIO(bundle.read("rows.csv")))
        return ReadResult(rows, {"format": "bundle"})


BUNDLE = archive_bytes({"rows.csv": b"id\n1\n2\n", "styles.xml": b"<styles/>"})


class GzipCsv:
    """A reader of gzip-compressed CSV, which decompresses it itself."""

    def read(self, path: Path) -> ReadResult:
        rows = pacsv.read_csv(io.BytesIO(gzip.decompress(path.read_bytes())))
        return ReadResult(rows, {"format": "csv.gz"})


GZIPPED_CSV = gzip.compress(b"id\n1\n2\n")
