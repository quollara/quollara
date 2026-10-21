"""Structural CSV parsing without repairing or dropping records."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from pathlib import Path
from typing import TextIO

import pyarrow as pa

from quollara.core.errors import SourceError
from quollara.formats._common import reject_gzip_content

_FIELDS: list[tuple[str, pa.DataType]] = [
    ("record_number", pa.int64()),
    ("line_start", pa.int64()),
    ("line_end", pa.int64()),
    ("is_header", pa.bool_()),
    ("raw_text", pa.large_string()),
    ("cells", pa.list_(pa.large_string())),
    ("field_count", pa.int64()),
    ("expected_fields", pa.int64()),
    ("parse_status", pa.string()),
]
_SCHEMA = pa.schema(_FIELDS)


class _RecordLines(Iterator[str]):
    """Captures exactly the physical lines consumed for a CSV record."""

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        self.lines: list[str] = []

    def __next__(self) -> str:
        line = next(self.stream)
        self.lines.append(line)
        return line


def records(path: Path, delimiter: str, encoding: str) -> pa.Table:
    """Reads every CSV record without business-column interpretation.

    Args:
        path: Local payload containing CSV bytes.
        delimiter: Field separator.
        encoding: Explicit text codec, decoded strictly.

    Returns:
        All records including the first header, physical locations, raw text,
        parsed cells, and width diagnostics. Empty files have no records.

    Raises:
        SourceError: If decoding, CSV syntax, or I/O prevents a complete read.
            No partial table is returned on failure.
    """
    # Batches bound Python object overhead; the snapshot remains one complete
    # Arrow table. newline="" preserves CR, LF, and CRLF in evidence.
    reject_gzip_content(path)
    batches: list[pa.RecordBatch] = []
    records: list[dict[str, object]] = []
    line_end = 0
    number = 0
    expected = 0
    try:
        with path.open("r", encoding=encoding, errors="strict", newline="") as stream:
            lines = _RecordLines(stream)
            parsed = csv.reader(lines, delimiter=delimiter, strict=True)
            for cells in parsed:
                number += 1
                if number == 1:
                    expected = len(cells)
                records.append(
                    {
                        "record_number": number,
                        "line_start": line_end + 1,
                        "line_end": parsed.line_num,
                        "is_header": number == 1,
                        "raw_text": "".join(lines.lines),
                        "cells": cells,
                        "field_count": len(cells),
                        "expected_fields": expected,
                        "parse_status": "ok"
                        if len(cells) == expected
                        else "field_count_mismatch",
                    }
                )
                line_end = parsed.line_num
                lines.lines.clear()
                if len(records) == 10_000:
                    batches.append(pa.RecordBatch.from_pylist(records, schema=_SCHEMA))
                    records.clear()
    except (csv.Error, UnicodeError, OSError, ValueError) as exc:
        raise SourceError(
            f"could not read CSV records starting at physical line {line_end + 1}: "
            f"{exc}; no partial snapshot was returned"
        ) from exc
    if records:
        batches.append(pa.RecordBatch.from_pylist(records, schema=_SCHEMA))
    return pa.Table.from_batches(batches, schema=_SCHEMA)
