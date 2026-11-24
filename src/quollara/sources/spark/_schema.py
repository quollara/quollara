"""Declared Spark schema to Arrow metadata, without importing Spark."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

import pyarrow as pa

from quollara.core import arrow


def declared_schema(schema: Mapping[str, Any]) -> pa.Schema:
    """Maps a Spark StructType JSON description to exact logical Arrow types.

    Args:
        schema: The native schema's ``jsonValue()`` description.

    Returns:
        Declared fields, preserving nullability, decimal precision and scale,
        and nested types. Unsupported logical types carry an explicit marker.
    """
    return pa.schema([_field(field) for field in schema["fields"]])


def _field(field: Mapping[str, Any]) -> pa.Field[pa.DataType]:
    dtype, problem = _type(field["type"])
    metadata: dict[bytes, bytes] = {}
    original = field.get("metadata", {})
    if original:
        metadata[b"quollara:spark_metadata"] = json.dumps(
            original, sort_keys=True
        ).encode()
    if original.get("__COLLATIONS"):
        problem = "spark collated strings do not have portable binary string semantics"
    if problem:
        metadata[arrow.UNSUPPORTED] = problem.encode()
        kind = field["type"]
        metadata[arrow.ENGINE_TYPE] = str(
            kind if isinstance(kind, str) else kind["type"]
        ).encode()
    return pa.field(
        field["name"],
        dtype,
        nullable=field.get("nullable", True) or pa.types.is_null(dtype),
        metadata=metadata or None,
    )


def _type(kind: str | Mapping[str, Any]) -> tuple[pa.DataType, str | None]:
    primitive: dict[str, pa.DataType] = {
        "void": pa.null(),
        "boolean": pa.bool_(),
        "byte": pa.int8(),
        "short": pa.int16(),
        "integer": pa.int32(),
        "long": pa.int64(),
        "float": pa.float32(),
        "double": pa.float64(),
        "string": pa.string(),
        "binary": pa.binary(),
        "date": pa.date32(),
        "timestamp": pa.timestamp("us", tz="UTC"),
        "timestamp_ntz": pa.timestamp("us"),
    }
    if isinstance(kind, str):
        if kind in primitive:
            return primitive[kind], None
        decimal = re.fullmatch(r"decimal\((\d+),(\d+)\)", kind)
        if decimal:
            return pa.decimal128(int(decimal[1]), int(decimal[2])), None
    else:
        if kind["type"] == "struct":
            fields = [_field(child) for child in kind["fields"]]
            return pa.struct(fields), _problems(fields)
        if kind["type"] == "array":
            item = _field(
                {
                    "name": "element",
                    "type": kind["elementType"],
                    "nullable": kind["containsNull"],
                }
            )
            return pa.list_(item), _problems([item])
        if kind["type"] == "map":
            key = _field({"name": "key", "type": kind["keyType"], "nullable": False})
            value = _field(
                {
                    "name": "value",
                    "type": kind["valueType"],
                    "nullable": kind["valueContainsNull"],
                }
            )
            # Arrow accepts Fields to retain map item nullability; its stubs
            # currently expose only the DataType overload.
            mapped = pa.map_(key, value)  # type: ignore[call-overload]
            return mapped, _problems([key, value])
    return (
        pa.string(),
        f"spark logical type {kind!r} has no supported exact Arrow representation",
    )


def _problems(fields: list[pa.Field[pa.DataType]]) -> str | None:
    problems = [
        field.metadata[b"quollara:unsupported"].decode()
        for field in fields
        if field.metadata and b"quollara:unsupported" in field.metadata
    ]
    return "; ".join(problems) or None
