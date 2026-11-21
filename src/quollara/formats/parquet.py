"""Parquet payload interpretation."""

from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from quollara.core.errors import ErrorType, SourceError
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
            The typed table and format metadata.

        Raises:
            SourceError: If the file is compressed, is not valid Parquet, or
                uses a Parquet feature Arrow cannot read.
        """
        reject_gzip_content(path)
        # Arrow's messages name the copy's path, so only their class is
        # said; the run logs them. Other errors, such as running out of
        # memory, are told by their own class.
        try:
            table = pq.read_table(path)
        except pa.ArrowNotImplementedError as exc:
            raise SourceError(
                "the file uses a Parquet feature that cannot be read "
                f"({type(exc).__name__})",
                error_type=ErrorType.NOT_SUPPORTED,
            ) from exc
        except (pa.ArrowInvalid, OSError) as exc:
            # Arrow reports a file cut short as an OSError.
            raise SourceError(
                f"the file is not valid Parquet ({type(exc).__name__})",
                reason="parquet_invalid",
                error_type=ErrorType.INVALID_DATA,
            ) from exc
        return ReadResult(table, {"format": "parquet"})
