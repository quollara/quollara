"""Exact Trino result metadata to Arrow, without importing the client."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import pyarrow as pa

from quollara.core import arrow
from quollara.core.errors import ErrorType, SourceError


def declared_schema(columns: Sequence[Sequence[Any]]) -> pa.Schema:
    """Map DB-API column descriptions, including empty result sets.

    Args:
        columns: Descriptions with the column name and Trino type string first.

    Returns:
        Logical Arrow fields. Nullability is conservatively unknown; unsupported
        types retain their native type and an explicit unsupported marker.

    Raises:
        ValueError: If column names are ambiguous under Trino's case folding.
    """
    names = [str(column[0]) for column in columns]
    if len({name.casefold() for name in names}) != len(names):
        raise SourceError(
            "Trino relations require unambiguous column names",
            error_type=ErrorType.NOT_SUPPORTED,
        )
    return pa.schema([_field(str(c[0]), str(c[1])) for c in columns])


def _parts(text: str) -> list[str]:
    """Split type arguments, preserving quoted field names and nested types."""
    parts, start, depth = [], 0, 0
    quoted = False
    for index, char in enumerate(text):
        if char == '"':
            quoted = not quoted
        elif not quoted:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            elif char == "," and depth == 0:
                parts.append(text[start:index].strip())
                start = index + 1
    parts.append(text[start:].strip())
    return parts


def _field(name: str, kind: str) -> pa.Field[pa.DataType]:
    dtype, problem = _type(kind)
    metadata = {b"quollara:trino_type": kind.encode()}
    if problem:
        metadata[arrow.UNSUPPORTED] = problem.encode()
        metadata[arrow.ENGINE_TYPE] = kind.encode()
    return pa.field(name, dtype, metadata=metadata)


def _type(kind: str) -> tuple[pa.DataType, str | None]:
    primitive: dict[str, pa.DataType] = {
        "unknown": pa.null(),
        "boolean": pa.bool_(),
        "tinyint": pa.int8(),
        "smallint": pa.int16(),
        "integer": pa.int32(),
        "bigint": pa.int64(),
        "real": pa.float32(),
        "double": pa.float64(),
        "varchar": pa.string(),
        "varbinary": pa.binary(),
        "date": pa.date32(),
        # Sent as Trino writes it as JSON text.
        "json": pa.json_(),
    }
    if kind in primitive:
        return primitive[kind], None
    if re.fullmatch(r"varchar\(\d+\)", kind):
        return pa.string(), None
    decimal = re.fullmatch(r"decimal\((\d+),\s*(\d+)\)", kind)
    if decimal:
        return pa.decimal128(int(decimal[1]), int(decimal[2])), None
    temporal = re.fullmatch(r"(timestamp|time)(?:\((\d+)\))?( with time zone)?", kind)
    if temporal:
        precision = int(temporal[2] or 3)
        if precision <= 6:
            if temporal[1] == "timestamp":
                return pa.timestamp("us", tz="UTC" if temporal[3] else None), None
            if temporal[3] is None:
                return pa.time64("us"), None
    children: list[pa.Field[pa.DataType]] = []
    dtype: pa.DataType | None = None
    if kind.startswith("array(") and kind.endswith(")"):
        children = [_field("item", kind[6:-1])]
        dtype = pa.list_(children[0])
    elif kind.startswith("row(") and kind.endswith(")"):
        for part in _parts(kind[4:-1]):
            match = re.fullmatch(r'("(?:""|[^"])+"|\w+)\s+(.+)', part)
            if match is None:
                break
            name = match[1]
            if name.startswith('"'):
                name = name[1:-1].replace('""', '"')
            children.append(_field(name, match[2]))
        else:
            if len({f.name.casefold() for f in children}) == len(children):
                dtype = pa.struct(children)
    if dtype is not None:
        problems = [
            f.metadata[b"quollara:unsupported"].decode()
            for f in children
            if f.metadata and b"quollara:unsupported" in f.metadata
        ]
        return dtype, "; ".join(problems) or None
    return pa.string(), f"trino type {kind!r} has no verified exact portable transport"


def python_value(value: Any, dtype: pa.DataType) -> Any:
    """Convert a driver's nested row tuples to the declared Arrow representation.

    Args:
        value: One native Python value returned by the driver.
        dtype: Declared, supported Arrow type.

    Returns:
        A value suitable for Arrow construction, preserving null containers.
    """
    if value is None:
        return None
    if pa.types.is_struct(dtype):
        return {
            field.name: python_value(item, field.type)
            for field, item in zip(dtype, value, strict=True)
        }
    if pa.types.is_list(dtype):
        return [python_value(item, dtype.value_type) for item in value]
    return value
