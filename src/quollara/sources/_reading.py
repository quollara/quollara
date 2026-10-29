"""How a source reads the payloads it fetches, decided before reading any."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import PurePath
from typing import Literal

import pyarrow as pa

from quollara.core.errors import ErrorType, SourceError
from quollara.core.format import Format
from quollara.formats import Csv, Parquet

type FormatName = Literal["csv", "parquet"]


class ReadingError(ValueError):
    """Reading options that cannot read a payload, and what helps.

    It is a ``ValueError`` when a source is declared. When a payload is
    known only once it is read, such as a ZIP member, a source raises
    :meth:`source_error` instead.

    Attributes:
        reason: What is wrong, without what helps.
        error_type: ``not_supported`` for a format or compression the built-in
            readers do not read; ``invalid_definition`` for options that do
            not fit the payload.
        helps: What helps, as a sentence, or None.
    """

    def __init__(
        self, reason: str, error_type: ErrorType, helps: str | None = None
    ) -> None:
        """Initializes the error; its message is the reason, then what helps."""
        advice = "" if helps is None else f"; {helps[0].lower()}{helps[1:].rstrip('.')}"
        super().__init__(f"{reason}{advice}")
        self.reason = reason
        self.error_type = error_type
        self.helps = helps

    def __reduce__(
        self,
    ) -> tuple[type[ReadingError], tuple[str, ErrorType, str | None]]:
        """Pickles the error by the arguments it was created with."""
        return type(self), (self.reason, self.error_type, self.helps)

    def source_error(self, subject: str | None = None) -> SourceError:
        """Returns the error a run records for this payload.

        Args:
            subject: What the payload belongs to, said before the reason,
                such as ``"resource 'abc'"``.
        """
        reason = self.reason if subject is None else f"{subject}: {self.reason}"
        return SourceError(reason, error_type=self.error_type, helps=self.helps)


@dataclass(frozen=True)
class Reading:
    """How a source interprets each payload it fetches.

    A reader object owns all of its settings. Otherwise a format name, or a
    payload's own name, chooses a built-in reader, configured by the CSV
    settings.

    Attributes:
        format: A reader object, a format name, or None to infer the format
            from each payload's name.
        csv: The CSV settings for a named or inferred CSV payload.
        member: The ZIP member to read, or None.
    """

    format: Format | FormatName | None = None
    csv: Csv = field(default_factory=Csv)
    member: str | None = None

    @classmethod
    def of(
        cls,
        format: str | Format | None,
        *,
        schema: Mapping[str, pa.DataType] | None = None,
        null_values: Sequence[str] | None = None,
        delimiter: str | None = None,
        encoding: str | None = None,
        member: str | None = None,
    ) -> Reading:
        """Validates a source's reading options, without reading anything.

        Args:
            format: ``"csv"``, ``"parquet"``, a reader object, or None.
            schema: CSV column types; not with a reader object.
            null_values: CSV missing-value markers; not with a reader object.
            delimiter: The CSV delimiter; not with a reader object.
            encoding: The CSV text encoding; not with a reader object.
            member: The ZIP member to read, or None.

        Returns:
            The reading.

        Raises:
            ValueError: If a format name, CSV option, or member is invalid,
                CSV options are given for Parquet, or CSV options are given
                beside a reader object, even with their default values.
            TypeError: If ``format`` is neither a format name nor a reader
                object.
        """
        if format is not None and not isinstance(format, str):
            if isinstance(format, type) or not isinstance(format, Format):
                raise TypeError("format must be 'csv', 'parquet', or a format reader")
            if any(v is not None for v in (schema, null_values, delimiter, encoding)):
                raise ValueError(
                    "put schema, null_values, delimiter, and encoding on the format "
                    "reader; do not also pass source-level CSV options"
                )
            reading = cls(format, Csv(), member)
        else:
            csv = Csv(
                schema={} if schema is None else schema,
                null_values=() if null_values is None else null_values,
                delimiter="," if delimiter is None else delimiter,
                encoding="utf-8" if encoding is None else encoding,
            )
            named = format_named(format) if format is not None else None
            reading = cls(named, csv, member)
            reading.chosen_reader()  # CSV options must suit a named format
        if member == "":
            raise ValueError("member must be a non-empty ZIP member name")
        return reading

    def with_listed_format(self, name: str | None) -> Reading:
        """Returns this reading, using a publisher's format if none was chosen.

        Args:
            name: The format a publisher lists, such as ``"CSV"``, or None.

        Raises:
            ValueError: If the listed format is used and is not CSV or
                Parquet.
        """
        if self.format is not None or not name:
            return self
        return replace(self, format=format_named(name))

    def chosen_reader(self) -> Format | None:
        """Returns the reader chosen as an object or by name.

        Returns:
            The reader, or None when each payload's name decides it.

        Raises:
            ValueError: If CSV options are given for Parquet.
        """
        if isinstance(self.format, str):
            return _built_in(self.format, self.csv)
        return self.format

    def reader_for(self, name: str) -> Format:
        """Returns the reader for a payload called ``name``.

        Raises:
            ValueError: If the format is not chosen and the name does not
                tell it, or CSV options are given for Parquet.
        """
        chosen = self.chosen_reader()
        return chosen if chosen is not None else _built_in(format_of(name), self.csv)

    def known_reader(self, name: str) -> Format | None:
        """Checks, before fetching it, that a payload called ``name`` can be read.

        Args:
            name: The payload's file name, as the source knows it.

        Returns:
            Its reader, or None for a ZIP archive whose single member, and so
            its format, is known only once it is read.

        Raises:
            ValueError: If the name has a compression extension Quollara's
                own readers do not read, or the format cannot be told from
                the name or the member.
        """
        if self.built_in:
            # A custom reader may read compressed bytes itself.
            reject_compressed_name(name)
        if self.member is not None:
            return self.reader_for(self.member)
        if PurePath(name).suffix.lower() == ".zip" and self.chosen_reader() is None:
            return None
        return self.reader_for(name)

    @property
    def built_in(self) -> bool:
        """Whether the payload is read by one of Quollara's own readers."""
        return self.format is None or isinstance(self.format, str | Csv | Parquet)

    @property
    def opens_zip_bytes(self) -> bool:
        """Whether ZIP bytes under another name are read as an archive.

        Quollara's own readers never read a ZIP file, so for them such bytes
        are an archive. A custom reader may read a format that is itself a
        ZIP file, such as a workbook, so it gets the bytes as they are.
        """
        return self.built_in


def format_named(name: str) -> FormatName:
    """Normalizes a format named by a caller or a publisher.

    Raises:
        ValueError: If the named format is not CSV or Parquet.
    """
    match name.lower():
        case "csv":
            return "csv"
        case "parquet":
            return "parquet"
        case _:
            raise ReadingError(
                f"unknown format {name.lower()!r}; expected 'csv' or 'parquet'",
                ErrorType.NOT_SUPPORTED,
            )


def format_of(name: str) -> FormatName:
    """Infers a format from a payload's file name.

    Raises:
        ValueError: If the extension does not identify CSV or Parquet.
    """
    match PurePath(name).suffix.lower():
        case ".csv":
            return "csv"
        case ".parquet" | ".pq":
            return "parquet"
        case _:
            raise ReadingError(
                f"cannot tell the format of {name!r} from its extension",
                ErrorType.INVALID_DEFINITION,
                helps="Pass format='csv' or format='parquet'.",
            )


def reject_compressed_name(name: str) -> None:
    """Rejects unsupported compression extensions before fetching.

    Raises:
        ValueError: If the name indicates unsupported compression.
    """
    if PurePath(name).suffix.lower() in {".gz", ".bz2", ".xz", ".zst"}:
        raise ReadingError(
            f"{name!r} uses unsupported compression",
            ErrorType.NOT_SUPPORTED,
            helps="Decompress it first.",
        )


def _built_in(file_format: FormatName, csv: Csv) -> Format:
    if file_format == "csv":
        return csv
    if csv != Csv():
        raise ReadingError(
            "schema, null_values, delimiter, and encoding apply to CSV files "
            "only; Parquet files carry their own types",
            ErrorType.INVALID_DEFINITION,
        )
    return Parquet()
