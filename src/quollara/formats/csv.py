"""CSV interpretation as business columns or diagnostic records."""

from __future__ import annotations

import codecs
import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import BinaryIO, Literal

import pyarrow as pa
import pyarrow.csv as pacsv

from quollara.core.errors import SourceError
from quollara.core.format import ReadResult
from quollara.formats._common import reject_gzip_content
from quollara.formats._csv_records import records


@dataclass(frozen=True)
class Csv:
    """An immutable CSV interpretation reusable across sources.

    Table mode maps the header to named business columns. Values remain text
    unless their types are declared; only empty fields become null unless
    additional markers are supplied. Wrong-width records fail the read.

    Records mode instead preserves every record, including the header and
    blank records, as diagnostic rows. It applies no type or null conversion.
    Both modes decode strictly and never repair malformed records.

    Attributes:
        schema: Declared column types in table mode; other columns are text.
            Copied so later changes to the caller's mapping have no effect.
        null_values: Additional missing-value markers in table mode, copied
            into an immutable tuple.
        delimiter: One ASCII character between fields, excluding NUL and
            line endings. The supported set is the same in both modes.
        encoding: Text encoding, resolved to its canonical codec name.
        mode: ``"table"`` for business columns or ``"records"`` for structural
            diagnostics, including raw text, cells, field counts, and lines.
    """

    schema: Mapping[str, pa.DataType] = field(default_factory=dict)
    null_values: Sequence[str] = ()
    delimiter: str = ","
    encoding: str = "utf-8"
    mode: Literal["table", "records"] = "table"

    def __post_init__(self) -> None:
        """Validates and freezes interpretation options without reading data.

        Raises:
            ValueError: If the mode, delimiter, or encoding is invalid, or
                records mode is combined with type or null conversion.
            TypeError: If schema values are not Arrow types or missing-value
                markers are not a sequence of strings.
        """
        if self.mode not in ("table", "records"):
            raise ValueError("CSV mode must be 'table' or 'records'")
        if not isinstance(self.delimiter, str) or len(self.delimiter) != 1:
            raise ValueError("delimiter must be a single character")
        if not self.delimiter.isascii() or self.delimiter in "\x00\r\n":
            raise ValueError(
                "delimiter must be an ASCII character other than NUL, CR, or LF"
            )
        try:
            # A binary codec must not be accepted as a text interpretation.
            io.TextIOWrapper(io.BytesIO(), encoding=self.encoding).close()
            encoding = codecs.lookup(self.encoding).name
        except (LookupError, TypeError) as exc:
            raise ValueError(
                f"encoding {self.encoding!r} is not a text encoding"
            ) from exc
        if isinstance(self.null_values, str):
            raise TypeError("null_values must be a sequence of strings, such as ['NA']")
        null_values = tuple(self.null_values)
        if any(not isinstance(marker, str) for marker in null_values):
            raise TypeError("null_values must contain strings")
        schema = dict(self.schema)
        for column, data_type in schema.items():
            if not isinstance(column, str):
                raise TypeError("schema column names must be strings")
            if not isinstance(data_type, pa.DataType):
                raise TypeError(
                    f"schema[{column!r}] is a {type(data_type).__name__}, not a "
                    "pyarrow type such as pa.int64()"
                )
        if self.mode == "records" and (schema or null_values):
            raise ValueError(
                "schema and null_values apply to CSV table mode only; "
                "records mode preserves original cells"
            )
        object.__setattr__(self, "schema", MappingProxyType(schema))
        object.__setattr__(self, "null_values", null_values)
        object.__setattr__(self, "encoding", encoding)

    def read(self, path: Path) -> ReadResult:
        """Interprets a complete CSV payload using the selected mode.

        Args:
            path: Local path containing the verified payload bytes.

        Returns:
            The table, input data-record count, and resolved reading options.
            In records mode, the first record is retained as the header and
            excluded from the count. Every subsequent record, including a
            blank record, counts once; quoted newlines do not add records.

        Raises:
            SourceError: If decoding or syntax prevents a complete read, or
                table-mode columns do not match the declared structure/types.
        """
        if self.mode == "records":
            table = records(path, self.delimiter, self.encoding)
            count = max(0, table.num_rows - 1)
        else:
            table = self._table(path)
            count = table.num_rows
        details = {
            "format": "csv",
            "csv_mode": self.mode,
            "encoding": self.encoding,
            "delimiter": self.delimiter,
        }
        if self.null_values:
            details["null_values"] = json.dumps(self.null_values)
        if self.schema:
            details["schema"] = json.dumps(
                {name: str(kind) for name, kind in self.schema.items()}, sort_keys=True
            )
        return ReadResult(table, count, details)

    def _table(self, path: Path) -> pa.Table:
        reject_gzip_content(path)
        # Quoted newlines are part of a record, not separate data rows.
        parse = pacsv.ParseOptions(delimiter=self.delimiter, newlines_in_values=True)
        read = pacsv.ReadOptions(encoding=self.encoding)
        names = _column_names(path, parse, read)
        missing = [column for column in self.schema if column not in names]
        if missing:
            raise SourceError(
                f"schema names {_columns(missing)}, which the file does not have; "
                f"its columns: {', '.join(names)}"
            )
        convert = pacsv.ConvertOptions(
            column_types={name: self.schema.get(name, pa.string()) for name in names},
            null_values=["", *self.null_values],
            strings_can_be_null=True,
            quoted_strings_can_be_null=True,
        )
        try:
            with _raw(path) as stream:
                return pacsv.read_csv(
                    stream,
                    read_options=read,
                    parse_options=parse,
                    convert_options=convert,
                )
        except (pa.ArrowInvalid, UnicodeError, OSError) as exc:
            raise SourceError(_conversion_problem(exc, names)) from exc


def _raw(path: Path) -> BinaryIO:
    # File objects avoid Arrow's filename-driven implicit decompression.
    return path.open("rb")


def _column_names(
    path: Path, parse: pacsv.ParseOptions, read: pacsv.ReadOptions
) -> list[str]:
    try:
        with (
            _raw(path) as stream,
            pacsv.open_csv(stream, parse_options=parse, read_options=read) as reader,
        ):
            return reader.schema.names
    except (pa.ArrowInvalid, UnicodeError, OSError) as exc:
        raise SourceError(f"could not read the CSV: {exc}") from exc


def _columns(names: list[str]) -> str:
    quoted = ", ".join(repr(name) for name in names)
    return f"column {quoted}" if len(names) == 1 else f"columns {quoted}"


_CONVERSION_ERROR = re.compile(
    r"In CSV column #(\d+): CSV conversion error to (.+?): invalid value '(.*)'"
)


def _conversion_problem(exc: Exception, names: list[str]) -> str:
    match = _CONVERSION_ERROR.search(str(exc))
    if match is None:
        return f"could not read the CSV: {exc}"
    index, type_name, value = match.groups()
    return f"column {names[int(index)]!r}: {value!r} is not a valid {type_name}"
