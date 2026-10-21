"""Resolve source options into shared format readers, without reading data."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePath
from typing import Literal

import pyarrow as pa

from quollara.core.format import Format
from quollara.formats import Csv, Parquet

type FormatName = Literal["csv", "parquet"]


def reading_options(
    file_format: str | Format | None,
    schema: Mapping[str, pa.DataType] | None = None,
    null_values: Sequence[str] | None = None,
    delimiter: str | None = None,
    encoding: str | None = None,
) -> tuple[FormatName | Format | None, Csv]:
    """Normalizes legacy CSV keywords or an explicit reader configuration.

    An explicit reader owns all parsing settings. Mixing it with source-level
    CSV keywords is rejected, including explicitly supplied default values.

    Returns:
        The named/explicit format choice and normalized CSV shorthand options.

    Raises:
        ValueError: If a format name or CSV option is invalid, or both reader
            and shorthand options are supplied.
        TypeError: If the format is not a supported name or reader.
    """
    if file_format is not None and not isinstance(file_format, str):
        if isinstance(file_format, type) or not isinstance(file_format, Format):
            raise TypeError("format must be 'csv', 'parquet', or a format reader")
        if any(v is not None for v in (schema, null_values, delimiter, encoding)):
            raise ValueError(
                "put schema, null_values, delimiter, and encoding on the format "
                "reader; do not also pass source-level CSV options"
            )
        return file_format, Csv()
    csv = Csv(
        schema={} if schema is None else schema,
        null_values=() if null_values is None else null_values,
        delimiter="," if delimiter is None else delimiter,
        encoding="utf-8" if encoding is None else encoding,
    )
    choice = format_named(file_format) if file_format is not None else None
    if choice is not None:
        reader(choice, csv)
    return choice, csv


def configured_format(
    name: str, file_format: str | Format | None, csv: Csv, member: str | None
) -> Format | None:
    """Resolves a reader, deferring automatic ZIP-member inference until read.

    Raises:
        ValueError: If the format, compression, member, or options are invalid.
    """
    reject_compressed_name(name)
    validate_member(member)
    if file_format is not None and not isinstance(file_format, str):
        return file_format
    if file_format is not None:
        chosen = format_named(file_format)
    elif member is not None:
        chosen = format_of(member)
    elif PurePath(name).suffix.lower() == ".zip":
        return None
    else:
        chosen = format_of(name)
    return reader(chosen, csv)


def reader(file_format: FormatName, csv: Csv) -> Format:
    """Builds a reader for a named format and legacy CSV options.

    Raises:
        ValueError: If CSV options are given for Parquet.
    """
    if file_format == "csv":
        return csv
    if csv != Csv():
        raise ValueError(
            "schema, null_values, delimiter, and encoding apply to CSV files "
            "only; Parquet files carry their own types"
        )
    return Parquet()


def format_named(name: str) -> FormatName:
    """Normalizes a format named by a caller or publisher.

    Raises:
        ValueError: If the named format is unsupported.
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


def format_of(name: str) -> FormatName:
    """Infers a format from a payload's name.

    Raises:
        ValueError: If the extension does not identify a supported format.
    """
    match PurePath(name).suffix.lower():
        case ".csv":
            return "csv"
        case ".parquet" | ".pq":
            return "parquet"
        case _:
            raise ValueError(
                f"cannot tell the format of {name!r} from its extension; "
                "pass format='csv' or format='parquet'"
            )


def reject_compressed_name(name: str) -> None:
    """Rejects unsupported compression extensions before fetching.

    Raises:
        ValueError: If the name indicates unsupported compression.
    """
    if PurePath(name).suffix.lower() in {".gz", ".bz2", ".xz", ".zst"}:
        raise ValueError(f"{name!r} uses unsupported compression; decompress it first")


def validate_member(member: str | None) -> None:
    """Validates an optional ZIP member name.

    Raises:
        ValueError: If the supplied name is empty.
    """
    if member == "":
        raise ValueError("member must be a non-empty ZIP member name")
