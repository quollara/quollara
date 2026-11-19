"""Validate run documents and turn them into tables, without storing them.

``to_tables([result.to_dict()])`` returns ``runs``, ``deliveries``,
``check_results``, ``warnings`` and ``engine_jobs``, plus deduplicated
``check_definitions``, as Arrow tables.
Their schemas are fixed, including when empty.
The SDK does not write these tables or access the checked data again.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from functools import cache
from typing import Any

import pyarrow as pa

from quollara.core import record
from quollara.core.definition import canonical_json, compact_json
from quollara.core.result import SCHEMA_VERSION

__all__ = ["schema", "to_tables", "validate"]


def schema() -> dict[str, Any]:
    """Returns an independent copy of the current published JSON Schema."""
    return record.schema()


def validate(document: Mapping[str, Any]) -> None:
    """Checks the shape and consistency of one run document.

    Args:
        document: A decoded JSON document of the current record version.

    Raises:
        ValueError: If the document is malformed, inconsistent, or uses an
            unsupported version. Rejected values are never quoted.
    """
    record.read(document)


def to_tables(documents: Iterable[Mapping[str, Any]]) -> dict[str, pa.Table]:
    """Returns six declared Arrow tables for results and check definitions.

    Counts stay integers; observed and required measurements are exact text
    with types. A run's ``slice`` and ``slice_types`` are JSON text with
    sorted keys, so one part of the data is one value to group by, and so
    are its ``labels``, so ``json_extract(labels, '$.pipeline')`` reads one.
    Each engine job is a row of ``engine_jobs``, so a query finds the run of
    an engine's job by its ``job_id``. Each run with a delivery is a row of
    ``deliveries``: one column per outcome's status and message, the
    parameters as JSON text with sorted keys, so a day's delivery is one
    value to group by, and what was found and the schemas as JSON text.
    Instants become UTC timestamps with microsecond precision.
    Errors are structs; only their arbitrary ``details`` maps become JSON
    text. Source details remain string-to-string maps. Every table carries
    ``quollara.schema_version`` metadata and retains its schema when empty.

    Identical copies of a run are included once within this batch. This
    function neither stores tables nor deduplicates against an external store.

    Args:
        documents: An iterable of decoded current-version run documents.

    Returns:
        Six Arrow tables keyed by ``runs``, ``deliveries``, ``check_results``,
        ``warnings``, ``engine_jobs`` and ``check_definitions``. Definitions are
        deduplicated by full version within this batch, and each
        ``definition`` is the record's ``definition`` object as JSON text.

    Raises:
        ValueError: If a document is invalid or two documents for one run ID
            have conflicting contents.
    """
    schemas = _schemas()
    rows: dict[str, list[dict[str, Any]]] = {name: [] for name in schemas}
    seen: dict[str, str] = {}
    definitions: dict[str, dict[str, Any]] = {}
    for document in documents:
        # Validation precedes serialization and table construction, so bad
        # input receives a record error, never a driver error quoting it.
        validate(document)
        encoded = json.dumps(
            dict(document), sort_keys=True, ensure_ascii=False, allow_nan=False
        )
        run_id = document["run"]["run_id"]
        if run_id in seen:
            if seen[run_id] != encoded:
                raise ValueError("Conflicting run records for the same run_id.")
            continue
        seen[run_id] = encoded
        rows["runs"].append(_physical(document["run"]))
        if document["delivery"] is not None:
            rows["deliveries"].append(_delivery_row(run_id, document["delivery"]))
        rows["check_results"].extend(_physical(row) for row in document["checks"])
        rows["warnings"].extend(_physical(row) for row in document["warnings"])
        rows["engine_jobs"].extend(_physical(row) for row in document["engine_jobs"])
        for definition in document["definitions"]:
            version = definition["check_version"]
            if version in definitions and definitions[version] != definition:
                raise ValueError("Conflicting definitions for the same check_version.")
            definitions[version] = definition
    rows["check_definitions"] = [
        _physical(definitions[version]) for version in sorted(definitions)
    ]
    return {
        name: pa.Table.from_pylist(rows[name], schema=declared)
        for name, declared in schemas.items()
    }


@cache
def _schemas() -> dict[str, pa.Schema]:
    # Field names and nullability follow the packaged contract, never a
    # sample of records. Physical encodings are explicitly chosen here.
    document = schema()
    error = pa.struct(
        [
            _field(key, value)
            for key, value in document["$defs"]["error"]["properties"].items()
        ]
    )
    properties = document["properties"]
    metadata: dict[bytes | str, bytes | str] = {
        b"quollara.schema_version": str(SCHEMA_VERSION).encode()
    }
    tables = {
        table: pa.schema(
            [
                pa.field(key, error) if key == "error" else _field(key, value)
                for key, value in row["properties"].items()
            ],
            metadata=metadata,
        )
        for table, row in (
            ("runs", properties["run"]),
            ("check_results", properties["checks"]["items"]),
            ("warnings", properties["warnings"]["items"]),
            ("engine_jobs", properties["engine_jobs"]["items"]),
            ("check_definitions", properties["definitions"]["items"]),
        )
    }
    deliveries = pa.schema(_DELIVERY_FIELDS, metadata=metadata)
    return {"runs": tables["runs"], "deliveries": deliveries, **tables}


def _outcome_fields(name: str) -> list[pa.Field[pa.DataType]]:
    return [
        pa.field(f"{name}_status", pa.string(), nullable=False),
        pa.field(f"{name}_message", pa.string()),
    ]


_DELIVERY_FIELDS: list[pa.Field[pa.DataType]] = [
    pa.field("run_id", pa.string(), nullable=False),
    pa.field("status", pa.string(), nullable=False),
    pa.field("version", pa.string(), nullable=False),
    pa.field("looked_at", pa.timestamp("us", tz="UTC"), nullable=False),
    pa.field("adapter", pa.string(), nullable=False),
    pa.field("adapter_version", pa.string(), nullable=False),
    pa.field("statement", pa.string(), nullable=False),
    pa.field("parameters", pa.string(), nullable=False),
    pa.field("parameter_types", pa.string(), nullable=False),
    *_outcome_fields("availability"),
    pa.field("found", pa.string(), nullable=False),
    *_outcome_fields("readable"),
    pa.field("expected_schema", pa.string()),
    pa.field("schema_status", pa.string()),
    pa.field("schema_message", pa.string()),
    pa.field(
        "schema_differences", pa.list_(pa.field("element", pa.string(), nullable=False))
    ),
    pa.field("observed_schema", pa.string()),
    pa.field("min_rows", pa.int64(), nullable=False),
    *_outcome_fields("rows"),
    pa.field("observed_rows", pa.int64()),
]


def _delivery_row(run_id: str, delivery: Mapping[str, Any]) -> dict[str, Any]:
    available, agreed = delivery["availability"], delivery["expected_schema"]
    observed = delivery["observed_schema"]
    return {
        "run_id": run_id,
        "status": delivery["status"],
        "version": delivery["version"],
        "looked_at": datetime.fromisoformat(delivery["looked_at"]).astimezone(UTC),
        "adapter": available["adapter"],
        "adapter_version": available["adapter_version"],
        "statement": available["statement"],
        "parameters": canonical_json(available["parameters"]),
        "parameter_types": canonical_json(available["parameter_types"]),
        "availability_status": available["status"],
        "availability_message": available["message"],
        "found": compact_json(available["found"]),
        "readable_status": delivery["readable"]["status"],
        "readable_message": delivery["readable"]["message"],
        "expected_schema": None
        if agreed is None
        else compact_json({key: agreed[key] for key in ("columns", "order", "extra")}),
        "schema_status": None if agreed is None else agreed["status"],
        "schema_message": None if agreed is None else agreed["message"],
        "schema_differences": None if agreed is None else list(agreed["differences"]),
        "observed_schema": None if observed is None else compact_json(observed),
        "min_rows": delivery["rows"]["min_rows"],
        "rows_status": delivery["rows"]["status"],
        "rows_message": delivery["rows"]["message"],
        "observed_rows": delivery["rows"]["observed"],
    }


def _field(name: str, definition: Mapping[str, Any]) -> pa.Field[pa.DataType]:
    kinds = definition.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    nullable = "null" in kinds or None in definition.get("enum", [])
    datatype: pa.DataType
    if name in ("started_at", "finished_at", "taken_at", "data_as_of", "modified_at"):
        datatype = pa.timestamp("us", tz="UTC")
    elif name == "details":
        datatype = pa.string()
    elif name == "source_details":
        # Arrow accepts fields; the installed stubs only accept data types.
        datatype = pa.map_(  # type: ignore[call-overload]
            pa.string(), pa.field("value", pa.string(), nullable=False)
        )
    elif "array" in kinds:
        datatype = pa.list_(pa.field("element", pa.string(), nullable=False))
    elif "integer" in kinds:
        datatype = pa.int64()
    else:
        datatype = pa.string()
    return pa.field(name, datatype, nullable=nullable)


def _physical(row: Mapping[str, Any]) -> dict[str, Any]:
    output = dict(row)
    if "definition" in output:
        output["definition"] = compact_json(output["definition"])
    for key in ("started_at", "finished_at", "taken_at", "data_as_of", "modified_at"):
        if output.get(key) is not None:
            output[key] = datetime.fromisoformat(output[key]).astimezone(UTC)
    if output.get("error") is not None:
        output["error"] = _physical(output["error"])
    if "details" in output:
        output["details"] = json.dumps(
            output["details"], ensure_ascii=False, allow_nan=False
        )
    for key in ("slice", "slice_types", "labels"):
        # Sorted keys: the same part of the data is the same text, to group by.
        if output.get(key) is not None:
            output[key] = canonical_json(output[key])
    if "source_details" in output:
        output["source_details"] = list(output["source_details"].items())
    for key in ("columns", "missing_columns", "invalid_columns"):
        if key in output:
            output[key] = list(output[key])
    return output
