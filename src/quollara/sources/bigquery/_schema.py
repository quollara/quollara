"""Preserve declared BigQuery types without importing an execution engine."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pyarrow as pa

from quollara.core import arrow


def declared_schema(fields: Sequence[Mapping[str, Any]]) -> pa.Schema:
    """Maps declared field metadata to exact Arrow types.

    Unsupported logical types retain a named placeholder with a reason;
    referencing them is an explicit runtime error, not a guessed conversion.

    Args:
        fields: BigQuery table field metadata, including precision and scale.

    Returns:
        The source schema, with source nullability and decimal constraints.
    """
    return pa.schema([_field(field) for field in fields])


def _field(field: Mapping[str, Any]) -> pa.Field[pa.DataType]:
    kind = str(field["type"]).upper()
    name = str(field["name"])
    metadata: dict[bytes, bytes] | None = None
    types: dict[str, pa.DataType] = {
        "STRING": pa.string(),
        "BYTES": pa.binary(),
        "INTEGER": pa.int64(),
        "INT64": pa.int64(),
        "FLOAT": pa.float64(),
        "FLOAT64": pa.float64(),
        "BOOLEAN": pa.bool_(),
        "BOOL": pa.bool_(),
        "DATE": pa.date32(),
        "TIME": pa.time64("us"),
        "DATETIME": pa.timestamp("us"),
        "TIMESTAMP": pa.timestamp("us", tz="UTC"),
        # Sent as BigQuery writes it as JSON text.
        "JSON": pa.json_(),
    }
    dtype: pa.DataType
    if kind in types:
        dtype = types[kind]
    elif kind in ("RECORD", "STRUCT"):
        children = [_field(child) for child in field.get("fields", [])]
        dtype = pa.struct(children)
        unsupported = [
            child.metadata[arrow.UNSUPPORTED]
            for child in children
            if child.metadata and arrow.UNSUPPORTED in child.metadata
        ]
        if unsupported:
            metadata = {
                arrow.UNSUPPORTED: b"; ".join(unsupported),
                arrow.ENGINE_TYPE: kind.encode(),
            }
    elif kind in ("NUMERIC", "BIGNUMERIC") and (
        kind == "NUMERIC" or "precision" in field
    ):
        precision = int(field.get("precision", 38))
        scale = int(field.get("scale", 0 if "precision" in field else 9))
        dtype = (
            pa.decimal128(precision, scale)
            if precision <= 38
            else pa.decimal256(precision, scale)
        )
    else:
        dtype = pa.string()
        reason = (
            f"bigquery column {name!r} has unsupported logical type {kind}; "
            "no exact portable Arrow representation is available"
        )
        metadata = {
            arrow.UNSUPPORTED: reason.encode(),
            arrow.ENGINE_TYPE: kind.encode(),
        }
    repeated = field.get("mode") == "REPEATED"
    if repeated:
        # Preserve unsupported logical metadata on the element too, so an
        # indexed access cannot mistake a placeholder for a portable value.
        dtype = pa.list_(pa.field("item", dtype, metadata=metadata))
    return pa.field(
        name,
        dtype,
        nullable=field.get("mode", "NULLABLE") == "NULLABLE",
        metadata=metadata,
    )
