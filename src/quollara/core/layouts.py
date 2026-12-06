"""File layouts: how the names of files and folders hold column values.

A folder of deliveries names each one, such as ``file_date=2026-11-12/`` or
``prices_20261112.csv``. A layout reads those values from a file's path,
relative to the folder, so they become columns of its rows, and says which
part of the folder holds the files for some values, so only that part is
listed. It reads names only, never files.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from datetime import date, datetime
from types import MappingProxyType

import pyarrow as pa

from quollara.core.date_formats import Layout, is_written_as, layout
from quollara.core.parse import can_parse, parse_value
from quollara.core.result import Scalar


class FileLayout(ABC):
    """How file and folder names hold column values.

    Attributes:
        columns: The columns the names hold, in the order they appear, with
            their types.
    """

    columns: Mapping[str, pa.DataType]

    @abstractmethod
    def match(self, path: str) -> dict[str, Scalar] | None:
        """Reads the values a file's path holds.

        Args:
            path: The file's path relative to the folder, with ``/``
                between its parts.

        Returns:
            The values by column, or None if the path does not follow the
            layout.
        """

    @abstractmethod
    def prefix(self, values: Mapping[str, Scalar]) -> str:
        """Returns the part of the folder that holds the files for some values.

        Such as ``"file_date=2026-11-12/"``; ``""`` when the values decide
        no folder, so the whole folder is listed.
        """

    def name(self, values: Mapping[str, Scalar]) -> str | None:
        """Returns the one path the values name, if they name exactly one."""
        return None


def _shown(value: Scalar) -> str:
    match value:
        case bool():
            return "true" if value else "false"
        case datetime() | date():
            return value.isoformat()
        case _:
            return str(value)


class Hive(FileLayout):
    """Folders named ``column=value``, one level per column, files inside.

    Example:
        ```python
        qa.layouts.Hive(file_date=pa.date32())  # file_date=2026-11-12/part-0.parquet
        qa.layouts.Hive(file_date=pa.date32(), region=pa.string())
        ```

    A value is read as its column's type by Quollara's rules for text, the
    same as a CSV value's; a folder whose value is not valid for its type
    does not follow the layout.
    """

    def __init__(self, **columns: pa.DataType) -> None:
        """Declares the columns, in the order their folders nest.

        Raises:
            TypeError: If no column is given, or a type is not a pyarrow type
                text can be read as.
        """
        if not columns:
            raise TypeError(
                "Hive needs its columns, such as Hive(file_date=pa.date32())"
            )
        for name, data_type in columns.items():
            if not isinstance(data_type, pa.DataType):
                raise TypeError(
                    f"{name}: {type(data_type).__name__} is not a pyarrow type "
                    "such as pa.date32()"
                )
            if not can_parse(data_type):
                raise TypeError(f"{name}: a folder name cannot be read as {data_type}")
        self.columns = MappingProxyType(dict(columns))

    def match(self, path: str) -> dict[str, Scalar] | None:
        """Reads ``column=value`` folders, then exactly one file name."""
        parts = path.split("/")
        if len(parts) != len(self.columns) + 1:
            return None
        values: dict[str, Scalar] = {}
        for part, (name, data_type) in zip(parts, self.columns.items(), strict=False):
            key, equals, text = part.partition("=")
            if key != name or not equals:
                return None
            try:
                values[name] = parse_value(text, data_type)
            except ValueError:
                return None
        return values

    def prefix(self, values: Mapping[str, Scalar]) -> str:
        """Returns the folders the leading values name."""
        folders = []
        for name in self.columns:
            if name not in values:
                break
            folders.append(f"{name}={_shown(values[name])}/")
        return "".join(folders)

    def __repr__(self) -> str:
        """Returns the layout as it is written."""
        given = ", ".join(f"{name}={kind}" for name, kind in self.columns.items())
        return f"Hive({given})"


_FIELD = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)(?::([^{}]*))?\}")


class Names(FileLayout):
    """Values written in file or folder names, by a pattern.

    Example:
        ```python
        qa.layouts.Names("prices_{file_date:%Y%m%d}.csv")
        qa.layouts.Names("{file_date:%Y-%m-%d}/positions_*.csv")
        ```

    A field ``{name:format}`` is a date, or a date and time, in a fixed-width
    format, as ``DateFormat`` reads one: ``%Y %m %d %H
    %M %S``. Its column is ``date32``, or ``timestamp[s]`` with a time. A
    field ``{name}`` is text, up to the next ``/``. ``*`` stands for any
    text within a name. Each field appears once.
    """

    def __init__(self, pattern: str) -> None:
        """Reads the pattern.

        Raises:
            TypeError: If the pattern is not text.
            ValueError: If it has no field, a field twice, a format that is
                not a fixed-width date format, or braces that are not a
                field.
        """
        if not isinstance(pattern, str):
            raise TypeError("pattern must be text, such as 'prices_{day:%Y%m%d}.csv'")
        self.pattern = pattern
        regex: list[str] = []
        columns: dict[str, pa.DataType] = {}
        self._formats: dict[str, Layout] = {}
        position = 0
        for found in _FIELD.finditer(pattern):
            regex.append(_literal(pattern[position : found.start()]))
            name, written = found.group(1), found.group(2)
            if name in columns:
                raise ValueError(f"{name} appears twice in the pattern")
            if written is None:
                columns[name] = pa.string()
                regex.append(f"(?P<{name}>[^/]+?)")
            else:
                try:
                    format = layout(written)
                except ValueError as exc:
                    raise ValueError(f"{name}: {exc}") from None
                self._formats[name] = format
                timed = any(part in format.positions for part in "HMS")
                columns[name] = pa.timestamp("s") if timed else pa.date32()
                regex.append(f"(?P<{name}>{format.pattern[1:-1]})")
            position = found.end()
        regex.append(_literal(pattern[position:]))
        if not columns:
            raise ValueError("a pattern needs at least one field, such as {day:%Y%m%d}")
        self.columns = MappingProxyType(columns)
        self._regex = re.compile("".join(regex))

    def match(self, path: str) -> dict[str, Scalar] | None:
        """Reads the fields of a path that follows the pattern."""
        found = self._regex.fullmatch(path)
        if found is None:
            return None
        values: dict[str, Scalar] = {}
        for name in self.columns:
            text = found.group(name)
            format = self._formats.get(name)
            if format is None:
                values[name] = text
                continue
            if not is_written_as(text, format):
                return None
            values[name] = _read(text, format)
        return values

    def prefix(self, values: Mapping[str, Scalar]) -> str:
        """Returns the leading folders that the values name in full."""
        *folders, _ = self.pattern.split("/")
        shown = []
        for folder in folders:
            written = self._render(folder, values)
            if written is None:
                break
            shown.append(f"{written}/")
        return "".join(shown)

    def name(self, values: Mapping[str, Scalar]) -> str | None:
        """Returns the path the values name, if the pattern has no ``*``."""
        return self._render(self.pattern, values)

    def _render(self, text: str, values: Mapping[str, Scalar]) -> str | None:
        if "*" in text:
            return None
        written = []
        position = 0
        for found in _FIELD.finditer(text):
            written.append(text[position : found.start()])
            name = found.group(1)
            if name not in values:
                return None
            format = self._formats.get(name)
            value = values[name]
            written.append(
                str(value) if format is None else _write(value, format.format)
            )
            position = found.end()
        written.append(text[position:])
        return "".join(written)

    def __repr__(self) -> str:
        """Returns the layout as it is written."""
        return f"Names({self.pattern!r})"


def _literal(text: str) -> str:
    if "{" in text or "}" in text:
        raise ValueError(f"braces that are not a field: {text!r}")
    return "[^/]*".join(re.escape(part) for part in text.split("*"))


def _read(text: str, format: Layout) -> Scalar:
    parts = {d: int(format.part(text, d)) for d in format.positions}
    year, month, day = parts.get("Y", 1), parts.get("m", 1), parts.get("d", 1)
    if any(d in parts for d in "HMS"):
        return datetime(
            year, month, day, parts.get("H", 0), parts.get("M", 0), parts.get("S", 0)
        )
    return date(year, month, day)


def _write(value: Scalar, format: str) -> str:
    if not isinstance(value, date):
        raise TypeError(f"{value!r} is not a date for the format {format!r}")
    moment = (
        value
        if isinstance(value, datetime)
        else datetime(value.year, value.month, value.day)
    )
    return (
        format.replace("%%", "\0")
        .replace("%Y", f"{moment.year:04d}")
        .replace("%m", f"{moment.month:02d}")
        .replace("%d", f"{moment.day:02d}")
        .replace("%H", f"{moment.hour:02d}")
        .replace("%M", f"{moment.minute:02d}")
        .replace("%S", f"{moment.second:02d}")
        .replace("\0", "%")
    )
