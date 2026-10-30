"""CSV interpretation as named, typed columns."""

from __future__ import annotations

import codecs
import io
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import BinaryIO, Literal

import pyarrow as pa
import pyarrow.csv as pacsv

from quollara.core.errors import ErrorType, SourceError
from quollara.core.format import ReadResult
from quollara.formats._common import reject_gzip_content


@dataclass(frozen=True)
class Csv:
    """An immutable CSV interpretation reusable across sources.

    The header maps to named columns. Values remain text unless their types
    are declared; only empty fields become null unless additional markers
    are supplied. A column with a value its declared type cannot hold is
    read as text, and reported as unreadable, with a reason that never
    quotes the value; the value is logged. Records with the wrong number
    of fields fail the read, which counts and numbers them without quoting
    their values. Decoding is strict; read failures do not produce a partial
    table.

    Attributes:
        schema: Declared column types; other columns are text.
            Copied so later changes to the caller's mapping have no effect.
        null_values: Additional missing-value markers, copied into an
            immutable tuple.
        delimiter: One ASCII character between fields, excluding NUL and
            line endings.
        encoding: Text encoding, resolved to its canonical codec name.
    """

    schema: Mapping[str, pa.DataType] = field(default_factory=dict)
    null_values: Sequence[str] = ()
    delimiter: str = ","
    encoding: str = "utf-8"

    def __post_init__(self) -> None:
        """Validates and freezes interpretation options without reading data.

        Raises:
            ValueError: If the delimiter or encoding is invalid.
            TypeError: If schema values are not Arrow types or missing-value
                markers are not a sequence of strings.
        """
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
        object.__setattr__(self, "schema", MappingProxyType(schema))
        object.__setattr__(self, "null_values", null_values)
        object.__setattr__(self, "encoding", encoding)

    def read(self, path: Path) -> ReadResult:
        """Interprets a complete CSV payload as named columns.

        Args:
            path: Local path containing the verified payload bytes.

        Returns:
            The table and resolved reading options. The header and blank
            lines are excluded from the table. Quoted newlines are part of
            their field and do not add records. A column with a value its
            declared type cannot hold is text, and is in
            ``unreadable_columns`` with why.

        Raises:
            SourceError: If decoding or syntax prevents a complete read, or a
                declared column is missing.
        """
        table, unreadable = self._table(path)
        details = {
            "format": "csv",
            "encoding": self.encoding,
            "delimiter": self.delimiter,
        }
        if self.null_values:
            details["null_values"] = json.dumps(self.null_values)
        if self.schema:
            details["schema"] = json.dumps(
                {name: str(kind) for name, kind in self.schema.items()}, sort_keys=True
            )
        return ReadResult(table, details, unreadable)

    def _table(self, path: Path) -> tuple[pa.Table, dict[str, str]]:
        reject_gzip_content(path)
        # Quoted newlines are part of a record, not separate data rows.
        parse = pacsv.ParseOptions(delimiter=self.delimiter, newlines_in_values=True)
        read = pacsv.ReadOptions(encoding=self.encoding)
        names = _column_names(path, parse, read)
        missing = [column for column in self.schema if column not in names]
        if missing:
            raise SourceError(
                f"schema names {_columns(missing)}, which the file does not have; "
                f"its columns: {', '.join(names)}",
                error_type=ErrorType.NOT_FOUND,
            )
        types = {name: self.schema.get(name, pa.string()) for name in names}
        unreadable: dict[str, str] = {}
        while True:
            convert = pacsv.ConvertOptions(
                column_types=types,
                null_values=["", *self.null_values],
                strings_can_be_null=True,
                quoted_strings_can_be_null=True,
            )
            try:
                with _raw(path) as stream:
                    table = pacsv.read_csv(
                        stream,
                        read_options=read,
                        parse_options=parse,
                        convert_options=convert,
                    )
                return table, unreadable
            except (pa.ArrowInvalid, UnicodeError, OSError) as exc:
                if _WRONG_WIDTH.search(str(exc)):
                    raise _wrong_widths(path, parse, read, exc) from exc
                problem = _conversion_problem(exc, names)
                if problem is None or types[problem[0]] == pa.string():
                    raise _unreadable(exc, names, self.encoding) from exc
                # A value its declared type cannot hold sets that column
                # aside, read as text; the other columns keep their types.
                # Arrow's message names the value, so only the log has it.
                column, reason = problem
                _logger.warning(
                    "Column %r could not be read as declared", column, exc_info=exc
                )
                unreadable[column] = reason
                types[column] = pa.string()


_logger = logging.getLogger(__name__)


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
        if _WRONG_WIDTH.search(str(exc)):
            raise _wrong_widths(path, parse, read, exc) from exc
        raise _unreadable(exc, [], read.encoding) from exc


def _unreadable(exc: Exception, names: list[str], encoding: str) -> SourceError:
    """Says why a CSV could not be read, without the reader's message.

    Arrow's messages can quote the file, so only what Quollara recognizes is
    said in words; any other error is named by its class, and the run logs
    it.
    """
    if _EMPTY.search(str(exc)):
        return SourceError(
            "could not read the CSV: it has no header row",
            error_type=ErrorType.INVALID_DATA,
        )
    found = _NOT_UTF8.search(str(exc))
    if isinstance(exc, UnicodeError) or found:
        index = int(found.group(1)) if found else None
        where = (
            f"column {names[index]!r}"
            if index is not None and index < len(names)
            else "the file"
        )
        return SourceError(
            f"{where} is not valid {encoding}",
            error_type=ErrorType.INVALID_DATA,
            helps="If the file is in another encoding, give it with encoding=.",
        )
    # Not every such failure is bad data: Arrow also refuses a valid field
    # longer than its block. The type is left to the error's class.
    return SourceError(f"could not read the CSV ({type(exc).__name__})")


def _wrong_widths(
    path: Path, parse: pacsv.ParseOptions, read: pacsv.ReadOptions, exc: Exception
) -> SourceError:
    """Says which rows have the wrong number of fields, without their values.

    pyarrow's own message quotes the row, so the file is read again, as
    text, to count and number such rows; this runs only once the read has
    failed.
    """
    found: list[tuple[int | None, int]] = []
    header = 0

    def note(row: pacsv.InvalidRow) -> Literal["skip"]:
        nonlocal header
        header = row.expected_columns
        found.append((row.number, row.actual_columns))
        return "skip"

    # Only a single-threaded read numbers rows when quoted newlines are
    # allowed. It numbers them as a spreadsheet does, a quoted newline
    # staying in its row.
    single = pacsv.ReadOptions(encoding=read.encoding, use_threads=False)
    counting = pacsv.ParseOptions(
        delimiter=parse.delimiter, newlines_in_values=True, invalid_row_handler=note
    )
    try:
        with (
            _raw(path) as stream,
            pacsv.open_csv(
                stream, read_options=single, parse_options=counting
            ) as reader,
        ):
            names = reader.schema.names
        # Reading the names reads the first rows too; the full read below
        # counts every row, those included.
        found.clear()
        text = pacsv.ConvertOptions(column_types=dict.fromkeys(names, pa.string()))
        with (
            _raw(path) as stream,
            pacsv.open_csv(
                stream,
                read_options=single,
                parse_options=counting,
                convert_options=text,
            ) as reader,
        ):
            for _ in reader:
                pass
    except (pa.ArrowInvalid, UnicodeError, OSError):
        found.clear()
    if not found:
        # The file could not be read again; pyarrow's counts still hold.
        match = _WRONG_WIDTH.search(str(exc))
        assert match is not None  # only called for this error
        expected, actual = match.groups()
        return SourceError(
            f"could not read the CSV: a row does not have the header's {expected} "
            f"fields; it has {actual}",
            error_type=ErrorType.INVALID_DATA,
        )
    shown = ", ".join(_row(number, width) for number, width in found[:3])
    more = f", and {len(found) - 3} more" if len(found) > 3 else ""
    rows = "1 row does" if len(found) == 1 else f"{len(found)} rows do"
    return SourceError(
        f"could not read the CSV: {rows} not have the header's {header} fields: "
        f"{shown}{more} (the header is row 1)",
        error_type=ErrorType.INVALID_DATA,
    )


def _row(number: int | None, width: int) -> str:
    return f"row {number} has {width}" if number is not None else f"one has {width}"


def _columns(names: list[str]) -> str:
    quoted = ", ".join(repr(name) for name in names)
    return f"column {quoted}" if len(names) == 1 else f"columns {quoted}"


_WRONG_WIDTH = re.compile(r"Expected (\d+) columns, got (\d+)")

_EMPTY = re.compile(r"Empty CSV file")

_NOT_UTF8 = re.compile(
    r"In CSV column #(\d+): CSV conversion error to string: invalid UTF8"
)

_CONVERSION_ERROR = re.compile(
    r"In CSV column #(\d+): CSV conversion error to (.+?): invalid value '(.*)'"
)


def _conversion_problem(exc: Exception, names: list[str]) -> tuple[str, str] | None:
    """The column a value could not be converted in, and why; None otherwise.

    The reason never quotes the value, which can be anything in the file.
    """
    match = _CONVERSION_ERROR.search(str(exc))
    if match is None:
        return None
    index, type_name, value = match.groups()
    column = names[int(index)]
    if not value:
        # Arrow trims spaces around a number, and reports a field of only
        # spaces as empty, though an empty field is a missing value.
        return column, (
            f"a field of only spaces or tabs is not a valid {type_name}, so the "
            "column was read as text; only an empty field is a missing value, "
            "unless null_values= lists it"
        )
    return column, (
        f"a value is not a valid {type_name}, so the column was read as text; "
        "if it marks a missing value, list it in null_values="
    )
