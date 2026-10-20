"""A run's failing rows as one table with provenance, and back again."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pyarrow as pa

from quollara.core.export import FailingRows
from quollara.core.result import RunResult

PROVENANCE_KEY = b"quollara"
"""The Parquet metadata key under which a file's provenance is stored."""


def provenance(result: RunResult, failing: FailingRows, column: str) -> dict[str, Any]:
    """Returns what ties a run's failing rows to the run and its data.

    Args:
        result: The run's result.
        failing: The run's failing rows.
        column: The name of the column listing each row's failed checks.
    """
    return {
        "run_id": result.run_id,
        "suite": result.suite,
        "dataset": result.dataset,
        "quollara_version": result.quollara_version,
        "started_at": result.started_at.isoformat(),
        "snapshot": result.snapshot.to_dict() if result.snapshot else None,
        "check_ids": list(failing.check_ids),
        "failed_checks_column": column,
    }


def to_table(result: RunResult, failing: FailingRows) -> pa.Table:
    """Returns every failing row once, with its checks and the run's provenance.

    The table is :meth:`FailingRows.combined`, with the provenance as JSON in
    its schema metadata under :data:`PROVENANCE_KEY`.
    """
    table = failing.combined()
    # combined() appends the column of failed checks last; its name avoids
    # the dataset's own columns.
    record = provenance(result, failing, table.column_names[-1])
    encoded = json.dumps(record).encode()
    metadata = {**(table.schema.metadata or {}), PROVENANCE_KEY: encoded}
    return table.replace_schema_metadata(metadata)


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
