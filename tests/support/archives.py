"""ZIP archives and a reader of ZIP-container formats, for source tests."""

import io
import zipfile
from pathlib import Path

import pyarrow.csv as pacsv

from quollara.core.format import ReadResult


def archive_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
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
