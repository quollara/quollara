"""Snowflake's column types as Arrow types, as the catalog declares them."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pyarrow as pa

from quollara.core import arrow


@dataclass(frozen=True, slots=True)
class Guard:
    """Values of a column that its Arrow type cannot hold, found in SQL.

    Attributes:
        condition: Given the column's SQL, the condition true where its value
            cannot be held.
        valid: What a valid value is, as messages say it.
    """

    condition: str
    valid: str


_INT64 = Guard(
    "({0} NOT BETWEEN -9223372036854775808 AND 9223372036854775807)",
    "a whole number that fits signed Int64",
)
_MICROSECONDS = Guard(
    "(MOD(DATE_PART(NANOSECOND, {0}), 1000) <> 0)",
    "a time to the microsecond",
)

_TYPES: dict[str, pa.DataType] = {
    "FLOAT": pa.float64(),
    "TEXT": pa.string(),
    "BOOLEAN": pa.bool_(),
    "BINARY": pa.binary(),
    "DATE": pa.date32(),
    "TIMESTAMP_NTZ": pa.timestamp("us"),
    "TIMESTAMP_TZ": pa.timestamp("us", "UTC"),
    "TIMESTAMP_LTZ": pa.timestamp("us", "UTC"),
    "TIME": pa.time64("us"),
    # Semi-structured values, sent as Snowflake writes them as JSON.
    "VARIANT": pa.json_(),
    "OBJECT": pa.json_(),
    "ARRAY": pa.json_(),
}


def declared_schema(
    columns: Sequence[Mapping[str, Any]],
) -> tuple[pa.Schema, dict[str, Guard]]:
    """Maps catalog columns to Arrow types, marking those without one.

    Args:
        columns: Each column's ``name``, ``type`` (``DATA_TYPE``),
            ``precision``, ``scale``, ``datetime_precision`` and ``nullable``,
            in order.

    Returns:
        The schema, and the guards of the columns whose type can hold a value
        the Arrow type cannot: a ``NUMBER`` of more than 18 digits read as
        Int64, a time with digits past the microsecond. A column whose type
        has no exact Arrow type keeps a placeholder with the reason.
    """
    fields = []
    guards: dict[str, Guard] = {}
    for column in columns:
        name, kind = str(column["name"]), str(column["type"]).upper()
        dtype: pa.DataType | None
        if kind == "NUMBER":
            precision, scale = int(column["precision"]), int(column["scale"])
            if scale == 0:
                dtype = pa.int64()
                if precision > 18:
                    guards[name] = _INT64
            else:
                dtype = pa.decimal128(precision, scale)
        else:
            dtype = _TYPES.get(kind)
            fraction = column.get("datetime_precision")
            if dtype is not None and fraction is not None and int(fraction) > 6:
                guards[name] = _MICROSECONDS
        nullable = str(column["nullable"]).upper() == "YES"
        if dtype is None:
            reason = (
                f"snowflake column {name!r} has type {kind}, which Quollara "
                "cannot read exactly"
            )
            fields.append(arrow.unsupported(name, kind, reason, nullable=nullable))
        else:
            fields.append(pa.field(name, dtype, nullable))
    return pa.schema(fields), guards
