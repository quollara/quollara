"""File formats: choosing one, and parsing a local copy into an Arrow table."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import BinaryIO, Literal, Protocol

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from quollara.core.errors import SourceError

type FileFormat = Literal["csv", "parquet"]
"""The file formats sources read."""


class Format(Protocol):
    """A file format: parses a local copy of a file into a table."""

    def read(self, path: Path) -> pa.Table:
        """Parses the file at ``path``.

        Raises:
            SourceError: If the file is not valid in this format.
        """
        ...


@dataclass(frozen=True)
class Csv:
    """CSV, read as text unless a column's type is declared.

    Values arrive exactly as written: no type is guessed, so ``01234`` stays
    ``01234``. Only an empty field is a missing value unless ``null_values``
    names other markers.

    Attributes:
        schema: Declared types by column name. Other columns are text.
        null_values: Markers, besides an empty field, that mean a missing
            value, in every column.
        delimiter: The character between fields.
    """

    schema: Mapping[str, pa.DataType] = field(default_factory=dict)
    null_values: tuple[str, ...] = ()
    delimiter: str = ","

    def read(self, path: Path) -> pa.Table:
        """Parses a CSV file whose first row names its columns.

        Raises:
            SourceError: If the file is compressed or not valid CSV, a
                declared column is missing, or a value does not fit its
                declared type.
        """
        _reject_gzip_content(path)
        # Values may contain newlines inside quotes. Allowing them costs some
        # parallelism, but a record split in two would change the data.
        parse = pacsv.ParseOptions(delimiter=self.delimiter, newlines_in_values=True)
        names = _column_names(path, parse)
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
                    stream, parse_options=parse, convert_options=convert
                )
        except pa.ArrowInvalid as exc:
            raise SourceError(_conversion_problem(exc, names)) from exc


@dataclass(frozen=True)
class Parquet:
    """Parquet, which carries its own types."""

    def read(self, path: Path) -> pa.Table:
        """Parses a Parquet file.

        Raises:
            SourceError: If the file is compressed or not valid Parquet.
        """
        _reject_gzip_content(path)
        try:
            return pq.read_table(path)
        except (pa.ArrowException, OSError) as exc:
            raise SourceError(f"could not read the Parquet file: {exc}") from exc


def csv_options(
    schema: Mapping[str, pa.DataType] | None, null_values: Sequence[str], delimiter: str
) -> Csv:
    """Validates CSV options as a user gave them.

    Raises:
        ValueError: If ``delimiter`` is not one character.
        TypeError: If a ``schema`` value is not a pyarrow type, or
            ``null_values`` is a single string.
    """
    if len(delimiter) != 1:
        raise ValueError("delimiter must be a single character")
    if isinstance(null_values, str):
        raise TypeError("null_values must be a sequence of strings, such as ['NA']")
    for column, data_type in (schema or {}).items():
        if not isinstance(data_type, pa.DataType):
            raise TypeError(
                f"schema[{column!r}] is a {type(data_type).__name__}, not a pyarrow "
                "type such as pa.int64()"
            )
    return Csv(dict(schema or {}), tuple(null_values), delimiter)


def format_named(name: str) -> FileFormat:
    """Returns the format a user or a portal names, such as ``"CSV"``.

    Raises:
        ValueError: If the format is not one sources read.
    """
    match name.lower():
        case "csv":
            return "csv"
        case "parquet":
            return "parquet"
        case _:
            raise ValueError(
                f"unknown format {name.lower()!r}; expected 'csv' or 'parquet'"
            )


def format_of(file_name: str) -> FileFormat:
    """Returns the format a file name's extension implies.

    Raises:
        ValueError: If the extension does not imply a format sources read.
    """
    match PurePath(file_name).suffix.lower():
        case ".csv":
            return "csv"
        case ".parquet" | ".pq":
            return "parquet"
        case _:
            raise ValueError(
                f"cannot tell the format of {file_name!r} from its extension; "
                "pass format='csv' or format='parquet'"
            )


def reject_compressed_name(file_name: str) -> None:
    """Rejects a file whose name says it is compressed.

    Raises:
        ValueError: If the name ends with a compression extension, such as
            ``.gz``. Compressed files are not supported yet.
    """
    match PurePath(file_name).suffix.lower():
        case ".gz" | ".bz2" | ".xz" | ".zst" | ".zip":
            raise ValueError(
                f"{file_name!r} is compressed; compressed files are not supported "
                "yet, so decompress it first"
            )


def reader(file_format: FileFormat, csv: Csv) -> Format:
    """Returns the parser for a format, with the CSV options given.

    Raises:
        ValueError: If CSV options are given for Parquet.
    """
    match file_format:
        case "csv":
            return csv
        case "parquet":
            if csv != Csv():
                raise ValueError(
                    "schema, null_values, and delimiter apply to CSV files only; "
                    "Parquet files carry their own types"
                )
            return Parquet()


def _reject_gzip_content(path: Path) -> None:
    # Compressed files are not supported yet. A name can hide compression,
    # so the gzip signature is checked in the bytes themselves.
    with path.open("rb") as file:
        if file.read(2) == b"\x1f\x8b":
            raise SourceError(
                "the file is gzip-compressed; compressed files are not supported "
                "yet, so decompress it first"
            )


def _raw(path: Path) -> BinaryIO:
    # pyarrow decompresses a path by its extension, but never a file object:
    # what is parsed is then exactly the bytes that were fingerprinted.
    return path.open("rb")


def _column_names(path: Path, parse: pacsv.ParseOptions) -> list[str]:
    try:
        with (
            _raw(path) as stream,
            pacsv.open_csv(stream, parse_options=parse) as reader,
        ):
            return reader.schema.names
    except pa.ArrowInvalid as exc:
        raise SourceError(f"could not read the CSV: {exc}") from exc


def _columns(names: list[str]) -> str:
    quoted = ", ".join(repr(name) for name in names)
    return f"column {quoted}" if len(names) == 1 else f"columns {quoted}"


_CONVERSION_ERROR = re.compile(
    r"In CSV column #(\d+): CSV conversion error to (.+?): invalid value '(.*)'"
)


def _conversion_problem(exc: pa.ArrowInvalid, names: list[str]) -> str:
    # pyarrow numbers columns from zero; users know them by name.
    match = _CONVERSION_ERROR.search(str(exc))
    if match is None:
        return f"could not read the CSV: {exc}"
    index, type_name, value = match.groups()
    return f"column {names[int(index)]!r}: {value!r} is not a valid {type_name}"
