"""A run's failing rows as one table with provenance, and back again."""

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from quollara.core import arrow
from quollara.core.export import FailingRows
from quollara.core.result import RunResult

PROVENANCE_KEY = b"quollara"
"""The Parquet metadata key under which a file's provenance is stored."""


PROVENANCE_VERSION = 1
"""The version of the provenance record; see ``RunResult.to_dict`` for the rules."""

RUN_FIELDS = (
    "run_id",
    "suite",
    "dataset",
    "runtime",
    "quollara_version",
    "started_at",
    "snapshot",
)
"""The fields of the JSON report that tie failing rows to their run and data."""


def provenance(result: RunResult, failing: FailingRows, **extra: Any) -> dict[str, Any]:
    """Returns what ties a run's failing rows to the run and its data.

    The run's fields are copied from ``result.to_dict()``, so they read
    exactly as in the JSON report, and join to it on ``run_id``. Only stable
    provenance is included: final timing and export outcome are not known
    until the destination finishes writing.

    Args:
        result: The run's result.
        failing: The run's failing rows.
        **extra: Further fields a destination records, such as its layout.
    """
    report = result.to_dict()
    return {
        "schema_version": PROVENANCE_VERSION,
        **{field: report[field] for field in RUN_FIELDS},
        "check_ids": list(failing.check_ids),
        "failed_checks_column": failing.failed_checks_column,
        **extra,
    }


def to_table(failing: FailingRows, record: Mapping[str, Any]) -> pa.Table:
    """Returns every failing row once, with its checks and its provenance.

    Args:
        failing: The run's failing rows.
        record: The run's :func:`provenance`.

    Returns:
        :meth:`FailingRows.combined`, with ``record`` as JSON in its schema
        metadata under :data:`PROVENANCE_KEY`.
    """
    table = failing.combined()
    encoded = json.dumps(record).encode()
    metadata = {**(table.schema.metadata or {}), PROVENANCE_KEY: encoded}
    return table.replace_schema_metadata(metadata)


def parquet_writable(failing: FailingRows) -> tuple[FailingRows, dict[str, str]]:
    """Returns failing rows as Parquet holds them, and the columns left out.

    A run-end encoded column is decoded, which keeps its values. A column
    Parquet cannot hold, such as an interval, is left out.

    Returns:
        The rows with the columns Parquet holds, and each column left out,
        with why.
    """
    # Columns are found by position, since a dataset may repeat a name;
    # selecting keeps the row count, even of no columns.
    rows = failing.rows
    kept: list[int] = []
    left_out: dict[str, str] = {}
    for index, field in enumerate(rows.schema):
        written = field.type
        if pa.types.is_run_end_encoded(written):
            written = written.value_type  # written decoded
        if _parquet_holds(written):
            kept.append(index)
        else:
            left_out[field.name] = f"Parquet cannot hold {field.type}"
    writable = rows.select(kept)
    for position, field in enumerate(writable.schema):
        if pa.types.is_run_end_encoded(field.type):
            column = arrow.decoded(writable.column(position))
            writable = writable.set_column(
                position, field.with_type(column.type), column
            )
    return FailingRows(rows=writable, indices=failing.indices), left_out


def _parquet_holds(arrow_type: pa.DataType) -> bool:
    # pyarrow's Parquet writer converts the schema when it is created, so
    # creating one says whether Parquet holds the type.
    try:
        pq.ParquetWriter(io.BytesIO(), pa.schema([("c", arrow_type)])).close()
    except pa.ArrowNotImplementedError:
        return False
    return True


def provenance_of(schema: pa.Schema) -> dict[str, Any] | None:
    """Returns the provenance stored in a schema's metadata, if any."""
    raw = (schema.metadata or {}).get(PROVENANCE_KEY)
    return json.loads(raw) if raw is not None else None


def from_table(table: pa.Table, record: Mapping[str, Any]) -> FailingRows:
    """Rebuilds a run's failing rows from a table written by :func:`to_table`."""
    column = str(record["failed_checks_column"])
    failed = table.column(column).to_pylist()
    indices = {
        check_id: pa.array(
            [row for row, ids in enumerate(failed) if check_id in (ids or ())],
            pa.int64(),
        )
        for check_id in record["check_ids"]
    }
    metadata = {
        key: value
        for key, value in (table.schema.metadata or {}).items()
        if key != PROVENANCE_KEY
    }
    rows = table.drop_columns([column]).replace_schema_metadata(metadata or None)
    return FailingRows(rows=rows, indices=indices)
