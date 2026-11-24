"""MySQL's column types as Arrow types, as the catalog declares them."""

from collections.abc import Mapping, Sequence
from typing import Any

import pyarrow as pa

from quollara.core import arrow

_SIGNED: dict[str, pa.DataType] = {
    "tinyint": pa.int16(),
    "smallint": pa.int16(),
    "mediumint": pa.int32(),
    "int": pa.int32(),
    "bigint": pa.int64(),
}
_UNSIGNED: dict[str, pa.DataType] = {
    "tinyint": pa.int16(),
    "smallint": pa.int32(),
    "mediumint": pa.int32(),
    "int": pa.int64(),
}
_TYPES: dict[str, pa.DataType] = {
    "float": pa.float32(),
    "double": pa.float64(),
    "char": pa.string(),
    "varchar": pa.string(),
    "tinytext": pa.string(),
    "text": pa.string(),
    "mediumtext": pa.string(),
    "longtext": pa.string(),
    "binary": pa.binary(),
    "varbinary": pa.binary(),
    "tinyblob": pa.binary(),
    "blob": pa.binary(),
    "mediumblob": pa.binary(),
    "longblob": pa.binary(),
    "date": pa.date32(),
    "datetime": pa.timestamp("us"),
    # Kept in UTC, and read in a UTC session.
    "timestamp": pa.timestamp("us", "UTC"),
    # Sent as MySQL writes it: normalized, with keys sorted.
    "json": pa.json_(),
}


def declared_schema(columns: Sequence[Mapping[str, Any]]) -> pa.Schema:
    """Maps catalog columns to Arrow types, marking those without one.

    Args:
        columns: Each column's ``name``, ``type`` (``DATA_TYPE``),
            ``column_type`` (``COLUMN_TYPE``, as ``int unsigned``),
            ``precision``, ``scale`` and ``nullable``, in order.

    Returns:
        The schema. A column whose type has no exact Arrow type keeps a
        placeholder, with the reason in its metadata; a check reading it is
        an error that gives the reason, and other columns are checked.
    """
    fields = []
    for column in columns:
        name = str(column["name"])
        kind = str(column["type"]).lower()
        declared = str(column["column_type"]).lower()
        unsigned = "unsigned" in declared
        dtype: pa.DataType | None
        if kind in _SIGNED:
            dtype = (_UNSIGNED if unsigned else _SIGNED).get(kind)
        elif kind == "decimal":
            precision, scale = int(column["precision"]), int(column["scale"])
            dtype = pa.decimal128(precision, scale) if precision <= 38 else None
        else:
            dtype = _TYPES.get(kind)
        nullable = str(column["nullable"]).upper() == "YES"
        if dtype is None:
            reason = (
                f"mysql column {name!r} has type {declared}, which Quollara "
                "cannot read exactly"
            )
            fields.append(arrow.unsupported(name, declared, reason, nullable=nullable))
        else:
            fields.append(pa.field(name, dtype, nullable))
    return pa.schema(fields)
