from datetime import UTC, datetime

import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.dataset import Dataset, Snapshot
from quollara.core.export import FailingRows
from quollara.core.result import SnapshotInfo
from quollara.core.runtime import ComputeResult, Plan, Runtime

TAKEN_AT = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)


class StaticDataset:
    """Dataset over an in-memory Arrow table."""

    def __init__(self, name: str, table: pa.Table) -> None:
        self._name = name
        self._table = table

    @property
    def name(self) -> str:
        return self._name

    def snapshot(self) -> Snapshot:
        info = SnapshotInfo(source="a static table", taken_at=TAKEN_AT)
        return Snapshot(self._table, info)


class RowCountingRuntime:
    """Runtime that supports only RowCount."""

    name = "row-counting"

    def supports(self, node_type: type[ir.Node]) -> bool:
        return node_type is ir.RowCount

    def compute(self, table: pa.Table, plan: Plan) -> ComputeResult:
        rows = table.num_rows
        values = {k: rows for k, m in plan.metrics.items() if self.supports(type(m))}
        errors = {k: "unsupported" for k in plan.metrics if k not in values}
        return ComputeResult(row_count=rows, values=values, errors=errors)


def test_protocols_are_implemented_structurally() -> None:
    dataset: Dataset = StaticDataset("letters", pa.table({"a": ["x", None]}))
    runtime: Runtime = RowCountingRuntime()
    plan = Plan(metrics={"rows": ir.row_count(), "nulls": ir.count(ir.col("a"))})

    result = runtime.compute(dataset.snapshot().table, plan)

    assert result == ComputeResult(
        row_count=2, values={"rows": 2}, errors={"nulls": "unsupported"}
    )


def test_compute_result_rejects_key_in_both_values_and_errors() -> None:
    with pytest.raises(ValueError, match="'m1'"):
        ComputeResult(row_count=0, values={"m1": 0}, errors={"m1": "missing column"})


def test_plan_rejects_a_key_that_is_both_a_metric_and_a_condition() -> None:
    with pytest.raises(ValueError, match="'k'"):
        Plan(metrics={"k": ir.row_count()}, failing_rows={"k": ir.col("a").is_null()})


def test_plan_rejects_a_negative_failing_rows_limit() -> None:
    with pytest.raises(ValueError, match="must not be negative"):
        Plan(metrics={}, failing_rows_limit=-1)


def test_compute_result_rejects_a_condition_both_captured_and_failed() -> None:
    failing = FailingRows(rows=pa.table({"a": [1]}), indices={"c": pa.array([0])})

    with pytest.raises(ValueError, match="'c'"):
        ComputeResult(row_count=1, errors={"c": "boom"}, failing_rows=failing)


def test_no_failing_rows_is_an_empty_table_without_indices() -> None:
    none = FailingRows.none()

    assert none.rows.num_rows == 0
    assert dict(none.indices) == {}
