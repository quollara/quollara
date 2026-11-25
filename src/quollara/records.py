"""Validate run records and turn them into tables, without storing them.

``to_tables([result.to_dict()])`` splits each record into the tables of one
model, as Arrow tables a warehouse appends:

- ``runs``, one row per run: the run, its source and its delivery;
- facts, one row per thing a run saw or decided, each carrying the run's
  ``run_id``, ``suite``, ``delivery_key`` and ``started_at``:
  ``delivery_steps``, ``check_results``, ``source_files``,
  ``source_columns``, ``schema_mismatches``, ``warnings`` and
  ``engine_jobs``;
- dimensions, one row per version of what was declared, shared by every run
  that used it: ``check_definitions``, ``check_columns``,
  ``delivery_definitions`` and ``expected_columns``; and two catalogues the
  SDK ships, ``reasons``, why a delivery step failed, and
  ``mismatch_kinds``, how columns can differ from those expected.

Their schemas are fixed, including when empty. The SDK does not write these
tables or access the checked data again.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

import pyarrow as pa

from quollara.core import record
from quollara.core.definition import canonical_json, compact_json
from quollara.core.reasons import CATALOGUE, MISMATCHES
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
    """Returns the model's tables for some run records, as Arrow tables.

    Each table's ``status`` is the status of its own row: the run's in
    ``runs``, the step's in ``delivery_steps``, the check's in
    ``check_results``. Times end in ``_at`` and are UTC timestamps with
    microseconds. Counts are 64-bit integers; observed and required values
    stay exact text, with their types. Maps (``labels``, ``slice``,
    ``details``, the delivery's parameters, what counted as ``missing``) are
    JSON text with sorted keys,
    so every engine reads them, and the same part of the data is one value
    to group by. An error is flattened into ``error_`` columns.

    Identical copies of a run are included once within this call, and each
    dimension holds each version once. This function neither stores tables
    nor deduplicates against an external store: a warehouse appends each
    run's rows once, keyed by ``run_id``, and merges dimensions on their
    version.

    Args:
        documents: Decoded current-version run documents.

    Returns:
        Tables keyed by name: ``runs``; ``delivery_steps``,
        ``check_results``, ``source_files``, ``source_columns``,
        ``schema_mismatches``, ``warnings`` and ``engine_jobs``;
        ``check_definitions``, ``check_columns``, ``delivery_definitions``,
        ``expected_columns``, ``reasons`` and ``mismatch_kinds``. Every
        table carries
        ``quollara.schema_version`` metadata.

    Raises:
        ValueError: If a document is invalid, or two documents for one run ID,
            or two definitions of one version, have different contents.
    """
    rows: dict[str, list[dict[str, Any]]] = {name: [] for name in _TABLES}
    seen: dict[str, str] = {}
    dimensions: dict[str, dict[tuple[Any, ...], dict[str, Any]]] = {
        name: {} for name in _DIMENSION_KEYS
    }
    for document in documents:
        # Validation precedes serialization and table construction, so bad
        # input receives a record error, never a driver error quoting it.
        validate(document)
        encoded = json.dumps(
            dict(document), sort_keys=True, ensure_ascii=False, allow_nan=False
        )
        run = document["run"]
        if run["run_id"] in seen:
            if seen[run["run_id"]] != encoded:
                raise ValueError("Conflicting run records for the same run_id.")
            continue
        seen[run["run_id"]] = encoded
        for name, table_rows in _split(document).items():
            if name not in _DIMENSION_KEYS:
                rows[name].extend(table_rows)
                continue
            kept = dimensions[name]
            for row in table_rows:
                key = tuple(row[column] for column in _DIMENSION_KEYS[name])
                if key in kept and kept[key] != row:
                    raise ValueError(f"Conflicting {name} for the same version.")
                kept[key] = row
    for name, kept in dimensions.items():
        rows[name] = [kept[key] for key in sorted(kept)]
    rows["reasons"] = _reasons()
    rows["mismatch_kinds"] = [
        {"kind": entry.kind, "meaning": entry.meaning} for entry in MISMATCHES
    ]
    return {
        name: pa.Table.from_pylist(rows[name], schema=declared)
        for name, declared in _TABLES.items()
    }


def _split(document: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Returns one record's rows, by table."""
    run = document["run"]
    head = {
        "run_id": run["run_id"],
        "suite": run["suite"],
        "delivery_key": run["delivery_key"],
        "started_at": _instant(run["started_at"]),
    }

    def facts(
        items: Iterable[Mapping[str, Any]],
        convert: Callable[[Mapping[str, Any]], dict[str, Any]] = dict,
    ) -> list[dict[str, Any]]:
        return [{**head, **convert(_without_run_id(item))} for item in items]

    checks = document["checks"]
    delivery = document["delivery_definition"]
    return {
        "runs": [_run(run)],
        "delivery_steps": facts(document["delivery_steps"], _with_details),
        "check_results": facts(checks, _check),
        "source_files": facts(document["source_files"], _with_times),
        "source_columns": facts(document["source_columns"]),
        "schema_mismatches": facts(document["schema_mismatches"]),
        "warnings": facts(document["warnings"], _with_details),
        "engine_jobs": facts(document["engine_jobs"]),
        "check_definitions": [
            {**row, "definition": compact_json(row["definition"])}
            for row in document["check_definitions"]
        ],
        "check_columns": [
            {"check_version": check["check_version"], "column_name": column}
            for check in checks
            for column in check["columns"]
        ],
        "delivery_definitions": []
        if delivery is None
        else [{k: v for k, v in delivery.items() if k != "expected_columns"}],
        "expected_columns": []
        if delivery is None
        else [
            {"delivery_version": delivery["delivery_version"], **column}
            for column in delivery["expected_columns"]
        ],
    }


def _run(run: Mapping[str, Any]) -> dict[str, Any]:
    row = {key: value for key, value in run.items() if key != "error"}
    for key in _TIMES:
        if key in row:
            row[key] = _instant(row[key])
    for key in (
        "labels",
        "slice",
        "slice_types",
        "source_details",
        "delivery_parameters",
        "delivery_parameter_types",
        "missing",
    ):
        # Sorted keys: the same part of the data is the same text, to group by.
        if row[key] is not None:
            row[key] = canonical_json(row[key])
    row.update(_error(run["error"]))
    return row


def _check(check: Mapping[str, Any]) -> dict[str, Any]:
    row = {key: value for key, value in check.items() if key != "error"}
    row.update(_error(check["error"]))
    return row


def _error(error: Mapping[str, Any] | None) -> dict[str, Any]:
    """Returns an error as ``error_`` columns, all None without one."""
    flat: dict[str, Any] = {f"error_{key}": None for key in _ERROR_KEYS}
    if error is not None:
        flat.update({f"error_{key}": error[key] for key in _ERROR_KEYS})
        flat["error_details"] = _json(error["details"])
    return flat


def _with_details(row: Mapping[str, Any]) -> dict[str, Any]:
    return {**row, "details": _json(row["details"])}


def _with_times(row: Mapping[str, Any]) -> dict[str, Any]:
    return {**row, "modified_at": _instant(row["modified_at"])}


def _without_run_id(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key != "run_id"}


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _instant(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value).astimezone(UTC)


def _reasons() -> list[dict[str, Any]]:
    return [
        {
            "step": entry.step,
            "code": entry.code,
            "meaning": entry.meaning,
            "details": list(entry.details),
        }
        for entry in CATALOGUE
    ]


_ERROR_KEYS = (
    "step",
    "type",
    "raised_by",
    "cause",
    "engine_code",
    "message",
    "details",
)
_TIMES = (
    "started_at",
    "finished_at",
    "source_taken_at",
    "source_data_as_of",
    "source_modified_at",
    "delivery_looked_at",
    "delivery_written_at",
)


def _text(name: str, nullable: bool = True) -> pa.Field[pa.DataType]:
    return pa.field(name, pa.string(), nullable=nullable)


def _count(name: str, nullable: bool = True) -> pa.Field[pa.DataType]:
    return pa.field(name, pa.int64(), nullable=nullable)


def _time(name: str, nullable: bool = True) -> pa.Field[pa.DataType]:
    return pa.field(name, pa.timestamp("us", tz="UTC"), nullable=nullable)


def _texts(name: str) -> pa.Field[pa.DataType]:
    return pa.field(
        name, pa.list_(pa.field("element", pa.string(), nullable=False)), nullable=False
    )


_HEAD = [
    _text("run_id", False),
    _text("suite", False),
    _text("delivery_key"),
    _time("started_at", False),
]
_ERROR = [
    _text("error_step"),
    _text("error_type"),
    _text("error_raised_by"),
    _text("error_cause"),
    _text("error_engine_code"),
    _text("error_message"),
    _text("error_details"),
]
_REQUIRED = [
    _text("required_minimum"),
    _text("required_minimum_type"),
    _text("required_maximum"),
    _text("required_maximum_type"),
]
_COLUMN = [
    _text("column_name", False),
    _count("ordinal_position", False),
    _text("data_type", False),
]
_PROBLEM = [
    _text("step", False),
    _text("type", False),
    _text("raised_by", False),
    _text("cause"),
    _text("engine_code"),
    _text("message", False),
    _text("details", False),
]

_FIELDS: dict[str, list[pa.Field[pa.DataType]]] = {
    "runs": [
        *_HEAD,
        _text("suite_version", False),
        _text("dataset", False),
        _text("where"),
        _text("labels", False),
        _text("slice"),
        _text("slice_types"),
        _text("runtime", False),
        _text("quollara_version", False),
        _time("finished_at", False),
        _count("rows_read"),
        _text("status", False),
        _text("missing", False),
        _text("source_name"),
        _text("source_kind"),
        _time("source_taken_at"),
        _time("source_data_as_of"),
        _time("source_modified_at"),
        _text("source_fingerprint_kind"),
        _text("source_fingerprint"),
        _text("source_fingerprint_covers"),
        _text("source_consistency"),
        _text("source_details", False),
        _text("engine_version"),
        _text("delivery_version"),
        _text("delivery_status"),
        _time("delivery_looked_at"),
        _count("delivery_rows"),
        _time("delivery_written_at"),
        _text("delivery_data_version"),
        _text("delivery_parameters"),
        _text("delivery_parameter_types"),
        *_ERROR,
    ],
    "delivery_steps": [
        *_HEAD,
        _text("step", False),
        _text("status", False),
        _text("reason"),
        _text("stopped_by"),
        _text("statement", False),
        _text("message"),
        _text("details", False),
    ],
    "check_results": [
        *_HEAD,
        _count("position", False),
        _text("check_id", False),
        _text("check_version", False),
        _text("rule_type", False),
        _text("description", False),
        _text("statement", False),
        _texts("columns"),
        _text("severity", False),
        _text("status", False),
        _text("stopped_by"),
        _count("applies_to"),
        _count("passing"),
        _count("failing"),
        _count("skipped"),
        _count("invalid"),
        _text("observed"),
        _text("observed_type"),
        _text("unit"),
        *_REQUIRED,
        _texts("missing_columns"),
        _texts("invalid_columns"),
        _text("message"),
        *_ERROR,
    ],
    "source_files": [
        *_HEAD,
        _text("location", False),
        _count("size"),
        _time("modified_at"),
        _text("sha256"),
    ],
    "source_columns": [*_HEAD, *_COLUMN],
    "schema_mismatches": [
        *_HEAD,
        _text("kind", False),
        _text("column_name"),
        _text("expected"),
        _text("observed"),
        _count("invalid"),
        _count("values"),
        _text("message", False),
    ],
    "warnings": [*_HEAD, _count("position", False), *_PROBLEM],
    "engine_jobs": [
        *_HEAD,
        _count("position", False),
        _text("step", False),
        _text("job_id", False),
    ],
    "check_definitions": [
        _text("check_version", False),
        _text("rule_type", False),
        _count("revision", False),
        _text("definition", False),
    ],
    "check_columns": [_text("check_version", False), _text("column_name", False)],
    "delivery_definitions": [
        _text("delivery_version", False),
        _text("adapter", False),
        _text("adapter_version", False),
        _count("min_rows", False),
        _text("order"),
        _text("extra"),
    ],
    "expected_columns": [_text("delivery_version", False), *_COLUMN],
    "reasons": [
        _text("step", False),
        _text("code", False),
        _text("meaning", False),
        _texts("details"),
    ],
    "mismatch_kinds": [_text("kind", False), _text("meaning", False)],
}
_TABLES: dict[str, pa.Schema] = {
    name: pa.schema(
        fields, metadata={b"quollara.schema_version": str(SCHEMA_VERSION).encode()}
    )
    for name, fields in _FIELDS.items()
}
# Each dimension's key: one row per value of it, however many runs used it.
_DIMENSION_KEYS: dict[str, tuple[str, ...]] = {
    "check_definitions": ("check_version",),
    "check_columns": ("check_version", "column_name"),
    "delivery_definitions": ("delivery_version",),
    "expected_columns": ("delivery_version", "column_name"),
}
