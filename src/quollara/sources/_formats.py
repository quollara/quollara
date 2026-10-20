"""Parsing a local copy of a file into an Arrow table."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Protocol

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from quollara.core.errors import SourceError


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
        _require_uncompressed(path)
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
        _require_uncompressed(path)
        try:
            return pq.read_table(path)
        except (pa.ArrowException, OSError) as exc:
            raise SourceError(f"could not read the Parquet file: {exc}") from exc


def _require_uncompressed(path: Path) -> None:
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
