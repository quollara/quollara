"""CSV interpretation as named, typed columns."""

from __future__ import annotations

import codecs
import io
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import BinaryIO, Literal

import pyarrow as pa
import pyarrow.csv as pacsv

from quollara.core.errors import ErrorType, SourceError
from quollara.core.format import ReadResult
from quollara.core.parse import Declared, can_parse
from quollara.formats._common import reject_gzip_content


@dataclass(frozen=True)
class Csv:
    """An immutable CSV interpretation reusable across sources.

    The header maps to named columns. Every column is read as text, exactly
    as written; a declared type says how a run reads the values, by the
    rules of :mod:`quollara.core.parse`, so a value it cannot hold makes only
    its row invalid. An empty field has no value; other text that marks a
    missing value, such as ``"N/A"``, is the suite's ``missing=``, for every
    source alike. Records with the wrong number of fields fail the
    read, which counts and numbers them without quoting their values, as
    does a quoted field that is never closed or has text after its closing
    quote. Decoding is strict; read failures do not produce a partial table.

    Attributes:
        schema: Declared column types; other columns are text.
            Copied so later changes to the caller's mapping have no effect.
        delimiter: One ASCII character between fields, excluding NUL and
            line endings.
        encoding: Text encoding, resolved to its canonical codec name.
    """

    schema: Mapping[str, pa.DataType] = field(default_factory=dict)
    delimiter: str = ","
    encoding: str = "utf-8"

    def __post_init__(self) -> None:
        """Validates and freezes interpretation options without reading data.

        Raises:
            ValueError: If the delimiter or encoding is invalid.
            TypeError: If schema values are not Arrow types text can be read
                as.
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
        schema = dict(self.schema)
        for column, data_type in schema.items():
            if not isinstance(column, str):
                raise TypeError("schema column names must be strings")
            if not isinstance(data_type, pa.DataType):
                raise TypeError(
                    f"schema[{column!r}] is a {type(data_type).__name__}, not a "
                    "pyarrow type such as pa.int64()"
                )
            if not can_parse(data_type):
                raise TypeError(
                    f"schema[{column!r}] is {data_type}, which a CSV value cannot "
                    "be read as; declare an integer, float, decimal128, bool, "
                    "date32, timestamp, time or string type"
                )
        object.__setattr__(self, "schema", MappingProxyType(schema))
        object.__setattr__(self, "encoding", encoding)

    def read(self, path: Path) -> ReadResult:
        """Interprets a complete CSV payload as named columns.

        Args:
            path: Local path containing the verified payload bytes.

        Returns:
            The table, every column text, and resolved reading options; each
            column with a declared type other than text is in ``declared``.
            The header and blank lines are excluded from the table. Quoted
            newlines are part of their field and do not add records.

        Raises:
            SourceError: If decoding or syntax prevents a complete read. A
                declared column the file lacks is not an error: its type
                applies to nothing.
        """
        table = self._table(path)
        details = {
            "format": "csv",
            "encoding": self.encoding,
            "delimiter": self.delimiter,
        }
        if self.schema:
            details["schema"] = json.dumps(
                {name: str(kind) for name, kind in self.schema.items()}, sort_keys=True
            )
        # A column the file lacks is not read, so its type applies to
        # nothing: a delivery's expected schema says it is missing, and a
        # check on it errors as for any missing column. The rest is read.
        declared = {
            name: Declared(kind, helps=_HELPS)
            for name, kind in self.schema.items()
            if not _is_text(kind) and name in table.column_names
        }
        return ReadResult(table, details, declared)

    def _table(self, path: Path) -> pa.Table:
        reject_gzip_content(path)
        # Quoted newlines are part of a record, not separate data rows.
        parse = pacsv.ParseOptions(delimiter=self.delimiter, newlines_in_values=True)
        read = pacsv.ReadOptions(encoding=self.encoding)
        names = _column_names(path, parse, read)
        # Every column is text, so that no value is lost on the way; a run
        # reads the declared types, value by value.
        text = {
            name: kind
            if _is_text(kind := self.schema.get(name, pa.string()))
            else pa.string()
            for name in names
        }
        convert = pacsv.ConvertOptions(
            column_types=text,
            null_values=[""],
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
        except (pa.ArrowInvalid, UnicodeError, OSError) as exc:
            if _WRONG_WIDTH.search(str(exc)):
                raise _wrong_widths(path, parse, read, exc) from exc
            raise _unreadable(exc, names, self.encoding) from exc
        # Arrow reads a quote that never closes, or text after a closing
        # quote, without an error, so a damaged file could lose its rows.
        refused = _bad_quotes(path, self.delimiter, self.encoding)
        if refused is not None:
            raise refused
        return table


_HELPS = (
    "If it marks a missing value, list it for the column in the suite's "
    "missing=; otherwise fix the data."
)


def _is_text(kind: pa.DataType) -> bool:
    # A declared text type is read as it is; any other is read as text.
    return (
        pa.types.is_string(kind)
        or pa.types.is_large_string(kind)
        or pa.types.is_string_view(kind)
    )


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
        # A header whose quote never closes holds the whole file, so no
        # header row ends: the quote is why.
        if _EMPTY.search(str(exc)) and (
            refused := _bad_quotes(path, parse.delimiter, read.encoding)
        ):
            raise refused from exc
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
            reason="data_invalid",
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
            reason="data_invalid",
            details={"encoding": encoding},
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
    failed. A quoted field that does not end where a field ends is the
    usual cause, and the better explanation, so it is looked for first.
    """
    refused = _bad_quotes(path, parse.delimiter, read.encoding)
    if refused is not None:
        return refused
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
            reason="data_invalid",
            details={"fields": int(actual), "expected_fields": int(expected)},
        )
    shown = ", ".join(_row(number, width) for number, width in found[:3])
    more = f", and {len(found) - 3} more" if len(found) > 3 else ""
    rows = "1 row does" if len(found) == 1 else f"{len(found)} rows do"
    first_row, fields = found[0]
    return SourceError(
        f"could not read the CSV: {rows} not have the header's {header} fields: "
        f"{shown}{more} (the header is row 1)",
        error_type=ErrorType.INVALID_DATA,
        reason="data_invalid",
        details={
            "rows": len(found),
            "first_row": first_row,
            "fields": fields,
            "expected_fields": header,
        },
    )


def _bad_quotes(path: Path, delimiter: str, encoding: str) -> SourceError | None:
    """Says where a quoted field does not end where a field ends, if one does.

    A quoted field must close, and its closing quote must be followed by the
    delimiter, a line ending, or the end of the file; inside it, a quote is
    written twice. A quote inside a field that does not start with one is a
    character of that field, as Arrow reads it. The file is scanned in
    blocks, so memory stays bounded, and a stretch without quotes is only
    searched for one.

    Returns:
        The error to raise, numbering the row where the field starts as
        ``_wrong_widths`` numbers rows; None if every quoted field ends well,
        or if the text cannot be decoded, which the read reports itself.
    """
    if delimiter == _QUOTE:
        return None  # a field cannot be quoted, so every quote is text
    patterns = _quoting(delimiter)
    try:
        found = _first_bad_row(path, encoding, patterns)
        if found is None:
            return None
        offset, closed = found
        row = 1 + _rows_before(path, encoding, patterns, offset)
    except UnicodeError:
        return None
    problem = "has text after its closing quote" if closed else "is never closed"
    return SourceError(
        f"could not read the CSV: the quoted field that starts in row {row} {problem}",
        error_type=ErrorType.INVALID_DATA,
        reason="data_invalid",
        details={"first_row": row},
    )


@dataclass(frozen=True)
class _Quoting:
    """Patterns of well-quoted records for one delimiter.

    Possessive quantifiers never give back what they matched, so a pattern
    never backtracks, and a match runs in time linear in the text.
    """

    rows: re.Pattern[str]  # complete records, each with its line ending
    row: re.Pattern[str]  # one complete record
    last: re.Pattern[str]  # a final record without a line ending
    partial: re.Pattern[str]  # the start of a record, cut by a block's end
    field: re.Pattern[str]  # a quoted field that closes


def _quoting(delimiter: str) -> _Quoting:
    d = re.escape(delimiter)
    quoted = r'"(?:[^"]|"")*+"'
    field = rf"(?:{quoted}|[^\"{d}\r\n][^{d}\r\n]*+|)"
    fields = rf"{field}(?:{d}{field})*+"
    row = rf"{fields}(?:\r\n|\n|\r)"
    # A field cut by the block's end: quoted and still open, or not quoted.
    cut = rf'(?:"(?:[^"]|"")*+"?|[^"{d}\r\n][^{d}\r\n]*+|)'
    return _Quoting(
        rows=re.compile(rf"(?:{row})*+"),
        row=re.compile(row),
        last=re.compile(rf"{fields}\Z"),
        partial=re.compile(rf"(?:{field}{d})*+{cut}\Z"),
        field=re.compile(rf"(?:{field}{d})*+{quoted}"),
    )


def _blocks(path: Path, encoding: str) -> Iterator[tuple[str, bool]]:
    """Yields the file's text in blocks, and whether each is the last."""
    decoder = codecs.getincrementaldecoder(encoding)()
    with _raw(path) as stream:
        while block := stream.read(_BLOCK):
            yield decoder.decode(block), False
    yield decoder.decode(b"", final=True), True


def _first_bad_row(
    path: Path, encoding: str, quoting: _Quoting
) -> tuple[int, bool] | None:
    """Finds the first record whose quoting is wrong.

    Returns:
        Where the record starts, in characters from the start of the file,
        and whether its bad field closed (and has text after its quote) or
        never did; None if every record is well quoted.
    """
    text = ""
    start = 0  # where text starts in the file; text starts a record
    for block, last in _blocks(path, encoding):
        text += block
        # A CRLF split between blocks reads as two line endings here, which
        # only adds an empty record: it cannot change what is well quoted.
        end = len(text)
        quote = text.find(_QUOTE)
        if quote < 0 and not last:
            # Without quotes, each line ending ends a record.
            cut = max(text.rfind("\n", 0, end), text.rfind("\r", 0, end)) + 1
            start, text = start + cut, text[cut:]
            continue
        if quote > 0:
            # Lines before the first quote are whole records too.
            skip = max(text.rfind("\n", 0, quote), text.rfind("\r", 0, quote)) + 1
            start, text, end = start + skip, text[skip:], end - skip
        matched = quoting.rows.match(text, 0, end)
        assert matched is not None  # it matches no record at least
        good = matched.end()
        if last:
            if good == end or quoting.last.match(text, good):
                return None
        elif quoting.partial.match(text, good, end):
            start, text = start + good, text[good:]
            continue
        return start + good, quoting.field.match(text, good) is not None
    return None  # pragma: no cover - the last block always returns


def _rows_before(path: Path, encoding: str, quoting: _Quoting, offset: int) -> int:
    """Counts the records that start before ``offset``, a record's start.

    Only a file already refused is read again, to number its bad row.
    """
    rows = 0
    text = ""
    start = 0
    for block, last in _blocks(path, encoding):
        text += block
        # A CR at the end of a block may start a CRLF, so it waits.
        end = len(text) - (not last and text.endswith("\r"))
        position = 0
        while start + position < offset:
            found = quoting.row.match(text, position, end)
            if found is None:
                break  # the record continues in the next block
            rows, position = rows + 1, found.end()
        start, text = start + position, text[position:]
        if start >= offset:
            break
    return rows


_BLOCK = 1 << 22

_QUOTE = '"'


def _row(number: int | None, width: int) -> str:
    return f"row {number} has {width}" if number is not None else f"one has {width}"


_WRONG_WIDTH = re.compile(r"Expected (\d+) columns, got (\d+)")

_EMPTY = re.compile(r"Empty CSV file")

_NOT_UTF8 = re.compile(
    r"In CSV column #(\d+): CSV conversion error to string: invalid UTF8"
)
