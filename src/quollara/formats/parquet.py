"""Parquet payload interpretation."""

from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from quollara.core.errors import SourceError
from quollara.core.format import ReadResult
from quollara.formats._common import reject_gzip_content


@dataclass(frozen=True)
class Parquet:
    """Reads Parquet using the types stored in the payload."""

    def read(self, path: Path) -> ReadResult:
        """Interprets a complete Parquet payload.

        Args:
            path: Local path containing the verified payload bytes.

        Returns:
            The typed table, its row count, and format metadata.

        Raises:
            SourceError: If the file is compressed or not valid Parquet.
        """
        reject_gzip_content(path)
        try:
            table = pq.read_table(path)
        except (pa.ArrowException, OSError) as exc:
            raise SourceError(f"could not read the Parquet file: {exc}") from exc
        return ReadResult(table, table.num_rows, {"format": "parquet"})
