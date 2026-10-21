from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

import pyarrow as pa
import pytest
from support.datasets import CountingDataset

from quollara.core import ir
from quollara.core.dataset import Dataset, SnapshotDataset, take_snapshot
from quollara.core.errors import SourceError, UnsupportedDatasetError
from quollara.core.export import FailingRows
from quollara.core.result import SnapshotInfo
from quollara.core.runtime import ComputeResult, Execution, Plan, Runtime

TAKEN_AT = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)


@runtime_checkable
class RowListDataset(Dataset, Protocol):
    """A way of reading other than a snapshot: rows as a list of dicts."""

    def rows(self) -> list[dict[str, Any]]: ...


class Letters:
    """A dataset offering its rows as a list, and no snapshot."""

    name = "letters"

    def rows(self) -> list[dict[str, Any]]:
        return [{"a": "x"}, {"a": None}]


class RowListRuntime:
    """Runtime that reads a dataset's rows() only, and computes row counts."""

    name = "row-list"

    def bind(self, dataset: Dataset) -> AbstractContextManager[Execution]:
        if not isinstance(dataset, RowListDataset):
            raise UnsupportedDatasetError(
                f"row-list cannot read dataset {dataset.name!r}: it reads rows()"
            )
        return self._read(dataset)

    @contextmanager
    def _read(self, dataset: RowListDataset) -> Iterator[Execution]:
        info = SnapshotInfo(source=f"rows of {dataset.name}", taken_at=TAKEN_AT)
        yield RowListExecution(dataset.rows(), info)


class RowListExecution:
    def __init__(self, rows: list[dict[str, Any]], snapshot: SnapshotInfo) -> None:
        self._rows = rows
        self.snapshot = snapshot
        self.schema = pa.Table.from_pylist(rows).schema

    def compute(self, plan: Plan) -> ComputeResult:
        rows = len(self._rows)
        values = {
            k: rows for k, m in plan.metrics.items() if isinstance(m, ir.RowCount)
        }
        errors = {k: "unsupported" for k in plan.metrics if k not in values}
        return ComputeResult(row_count=rows, values=values, errors=errors)


def test_protocols_are_implemented_structurally() -> None:
    dataset: Dataset = Letters()
    runtime: Runtime = RowListRuntime()
    plan = Plan(metrics={"rows": ir.row_count(), "nulls": ir.count(ir.col("a"))})

    with runtime.bind(dataset) as execution:
        result = execution.compute(plan)

    assert execution.snapshot.source == "rows of letters"
    assert result == ComputeResult(
        row_count=2, values={"rows": 2}, errors={"nulls": "unsupported"}
    )


def test_a_runtime_refuses_other_ways_of_reading_without_reading() -> None:
    # The dataset can take a snapshot, but this runtime does not read
    # snapshots, so it must not fall back on taking one.
    dataset = CountingDataset({"a": ["x", None]})

    with pytest.raises(UnsupportedDatasetError, match="it reads rows"):
        RowListRuntime().bind(dataset)

    assert dataset.snapshots == 0


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (OSError("disk unavailable"), "disk unavailable"),
        (SourceError("HTTP 404"), "HTTP 404"),
    ],
    ids=["unexpected", "source_error"],
)
def test_take_snapshot_names_the_dataset_in_any_failure(
    error: Exception, message: str
) -> None:
    class Failing:
        name = "orders"

        def snapshot(self) -> Any:
            raise error

    with pytest.raises(SourceError) as excinfo:
        take_snapshot(Failing())

    assert str(excinfo.value) == f"could not read dataset 'orders': {message}"


def test_a_dataset_with_a_snapshot_is_a_snapshot_dataset() -> None:
    assert isinstance(CountingDataset({"a": [1]}), SnapshotDataset)
    assert not isinstance(Letters(), SnapshotDataset)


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
