"""PostgreSQL's column types as Arrow types, as the catalog declares them."""

from collections.abc import Mapping, Sequence
from typing import Any

import pyarrow as pa

_TYPES: dict[str, pa.DataType] = {
    "bool": pa.bool_(),
    "int2": pa.int16(),
    "int4": pa.int32(),
    "int8": pa.int64(),
    "float4": pa.float32(),
    "float8": pa.float64(),
    "text": pa.string(),
    "varchar": pa.string(),
    "name": pa.string(),
    "uuid": pa.string(),
    "bytea": pa.binary(),
    "date": pa.date32(),
    "timestamp": pa.timestamp("us"),
    "timestamptz": pa.timestamp("us", "UTC"),
    "time": pa.time64("us"),
}

# Types read as text: their values are kept exactly as PostgreSQL writes them.
AS_TEXT = frozenset({"uuid", "name"})


def declared_schema(columns: Sequence[Mapping[str, Any]]) -> pa.Schema:
    """Maps catalog columns to Arrow types, marking those without one.

    Args:
        columns: Each column's ``name``, ``type`` (the base type's name, as
            ``int4``), ``typmod``, and ``nullable``, in order.

    Returns:
        The schema. A column whose type has no exact Arrow type keeps a
        placeholder, with the reason in its metadata; a check reading it is
        an error that gives the reason, and other columns are checked.
    """
    fields = []
    for column in columns:
        name, kind = str(column["name"]), str(column["type"])
        dtype = _TYPES.get(kind)
        if kind == "numeric":
            dtype = _numeric(int(column["typmod"]))
        metadata = None
        if dtype is None:
            reason = (
                f"postgres column {name!r} has type {_described(kind)}, which "
                "Quollara cannot read exactly"
            )
            metadata = {b"quollara:unsupported": reason.encode()}
        fields.append(
            pa.field(name, dtype or pa.string(), bool(column["nullable"]), metadata)
        )
    return pa.schema(fields)


def _numeric(typmod: int) -> pa.DataType | None:
    """``numeric(p, s)`` with 1 <= p <= 38 and 0 <= s <= p; else none."""
    if typmod < 4:
        # numeric without a precision holds any number of digits.
        return None
    precision = ((typmod - 4) >> 16) & 0xFFFF
    scale = (typmod - 4) & 0xFFFF
    if scale >= 0x8000:
        scale -= 0x10000  # a negative scale, since PostgreSQL 15
    if not 1 <= precision <= 38 or not 0 <= scale <= precision:
        return None
    return pa.decimal128(precision, scale)


def _described(kind: str) -> str:
    if kind == "numeric":
        return "numeric without a precision of at most 38 digits"
    if kind == "bpchar":
        return "character(n), whose values are padded with spaces"
    return kind
