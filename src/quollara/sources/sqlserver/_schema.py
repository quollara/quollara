"""Preserve declared SQL Server types independently of result-set inference."""

from collections.abc import Mapping, Sequence
from typing import Any

import pyarrow as pa

from quollara.core import arrow


def declared_schema(columns: Sequence[Mapping[str, Any]]) -> pa.Schema:
    """Map catalog columns to exact portable types, marking unsupported types.

    Args:
        columns: Catalog metadata with name, type, precision, scale and nullable.

    Returns:
        An Arrow schema. Unsupported fields retain a named placeholder carrying
        a reason; they are never interpreted as text by the compiler.
    """
    fields = []
    for column in columns:
        name, kind = str(column["name"]), str(column["type"])
        scale = int(column["scale"])
        types: dict[str, pa.DataType] = {
            "bit": pa.bool_(),
            "tinyint": pa.int16(),
            "smallint": pa.int16(),
            "int": pa.int32(),
            "bigint": pa.int64(),
            "real": pa.float32(),
            "float": pa.float32() if int(column["precision"]) <= 24 else pa.float64(),
            "char": pa.string(),
            "varchar": pa.string(),
            "nchar": pa.string(),
            "nvarchar": pa.string(),
            "binary": pa.binary(),
            "varbinary": pa.binary(),
            "timestamp": pa.binary(),
            "date": pa.date32(),
            "smalldatetime": pa.timestamp("us"),
            "money": pa.decimal128(19, 4),
            "smallmoney": pa.decimal128(10, 4),
        }
        dtype = types.get(kind)
        if kind in ("decimal", "numeric"):
            dtype = pa.decimal128(int(column["precision"]), scale)
        elif kind == "datetime2" and scale <= 6:
            dtype = pa.timestamp("us")
        elif kind == "time" and scale <= 6:
            dtype = pa.time64("us")
        nullable = bool(column["nullable"])
        if dtype is None:
            reason = (
                f"sqlserver column {name!r} has unsupported logical type "
                f"{kind} (scale {scale}); no verified exact portable transport"
            )
            fields.append(arrow.unsupported(name, kind, reason, nullable=nullable))
        else:
            fields.append(pa.field(name, dtype, nullable))
    return pa.schema(fields)
