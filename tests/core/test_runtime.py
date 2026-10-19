import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.export import FailingRows
from quollara.core.runtime import ComputeResult, Plan, Runtime


class StaticDataset:
    """Dataset over an in-memory Arrow table."""

    def __init__(self, name: str, table: pa.Table) -> None:
        self._name = name
        self._table = table

    @property
    def name(self) -> str:
        return self._name

    def read(self) -> pa.RecordBatchReader:
        return pa.RecordBatchReader.from_batches(
            self._table.schema, self._table.to_batches()
        )


class RowCountingRuntime:
    """Runtime that supports only RowCount, computed by reading every batch."""

    name = "row-counting"

    def supports(self, node_type: type[ir.Node]) -> bool:
        return node_type is ir.RowCount

    def compute(self, dataset: Dataset, plan: Plan) -> ComputeResult:
        rows = dataset.read().read_all().num_rows
        values = {k: rows for k, m in plan.metrics.items() if self.supports(type(m))}
        errors = {k: "unsupported" for k in plan.metrics if k not in values}
        return ComputeResult(row_count=rows, values=values, errors=errors)


def test_protocols_are_implemented_structurally() -> None:
    dataset: Dataset = StaticDataset("letters", pa.table({"a": ["x", None]}))
    runtime: Runtime = RowCountingRuntime()
    plan = Plan(metrics={"rows": ir.row_count(), "nulls": ir.count(ir.col("a"))})

    result = runtime.compute(dataset, plan)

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
