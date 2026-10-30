from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

import pyarrow as pa
import pytest
from support.datasets import CountingDataset, Letters

from quollara.core import ir
from quollara.core.capture import FailingRows, InMemoryRows
from quollara.core.dataset import Dataset
from quollara.core.errors import (
    ExecutionError,
    QuollaraError,
    UnsupportedDatasetError,
)
from quollara.core.result import SnapshotInfo
from quollara.core.runtime import (
    ComputeResult,
    Execution,
    InvalidValues,
    Plan,
    Runtime,
)


class RemoteRows:
    """Captured rows a runtime would transfer only on request."""

    @property
    def counts(self) -> Mapping[str, int]:
        return {"c": 0}

    def materialize(self) -> FailingRows:
        return FailingRows(
            pa.table({"n": pa.array([], pa.int64())}), {"c": pa.array([], pa.int64())}
        )


ROWS = ir.row_count()
UNSUPPORTED = ExecutionError("not supported here")


TAKEN_AT = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)


@runtime_checkable
class RowListDataset(Dataset, Protocol):
    """A way of reading other than a snapshot: rows as a list of dicts."""

    def rows(self) -> list[dict[str, Any]]: ...


class RowListRuntime:
    """Runtime that reads a dataset's rows() only, and computes row counts."""

    name = "row-list"

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        if where is not None:
            raise NotImplementedError("row-list reads every row")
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
        self.invalid_values: dict[str, InvalidValues] = {}

    def compute(self, plan: Plan) -> ComputeResult:
        rows = len(self._rows)
        values = {
            k: rows for k, m in plan.metrics.items() if isinstance(m, ir.RowCount)
        }
        errors: dict[str, QuollaraError] = {
            k: UNSUPPORTED for k in plan.metrics if k not in values
        }
        return ComputeResult(row_count=rows, values=values, errors=errors)


class TestPlan:
    def test_rejects_a_key_that_is_both_a_metric_and_a_condition(self) -> None:
        with pytest.raises(ValueError, match="'k'"):
            Plan(
                metrics={"k": ir.row_count()}, failing_rows={"k": ir.col("a").is_null()}
            )

    def test_rejects_a_negative_failing_rows_limit(self) -> None:
        with pytest.raises(ValueError, match="must not be negative"):
            Plan(metrics={}, failing_rows_limit=-1)

    def test_a_scope_must_name_a_key_of_the_plan(self) -> None:
        with pytest.raises(ValueError, match="neither metrics nor conditions"):
            Plan(metrics={"rows": ROWS}, scopes={"other": ir.col("Active")})


class TestComputeResult:
    def test_a_condition_captured_remotely_cannot_also_be_an_error(self) -> None:
        with pytest.raises(ValueError, match="'c'"):
            ComputeResult(0, errors={"c": UNSUPPORTED}, failing_rows=RemoteRows())

    def test_rejects_key_in_both_values_and_errors(self) -> None:
        with pytest.raises(ValueError, match="'m1'"):
            ComputeResult(row_count=0, values={"m1": 0}, errors={"m1": UNSUPPORTED})

    def test_rejects_a_condition_both_captured_and_failed(self) -> None:
        failing = FailingRows(rows=pa.table({"a": [1]}), indices={"c": pa.array([0])})

        with pytest.raises(ValueError, match="'c'"):
            ComputeResult(
                row_count=1,
                errors={"c": UNSUPPORTED},
                failing_rows=InMemoryRows(failing),
            )


class TestRuntime:
    def test_protocols_are_implemented_structurally(self) -> None:
        dataset: Dataset = Letters()
        runtime: Runtime = RowListRuntime()
        plan = Plan(metrics={"rows": ir.row_count(), "nulls": ir.count(ir.col("a"))})

        with runtime.bind(dataset) as execution:
            result = execution.compute(plan)

        assert execution.snapshot.source == "rows of letters"
        assert result == ComputeResult(
            row_count=2, values={"rows": 2}, errors={"nulls": UNSUPPORTED}
        )

    def test_a_runtime_refuses_other_ways_of_reading_without_reading(self) -> None:
        # The dataset can take a snapshot, but this runtime does not read
        # snapshots, so it must not fall back on taking one.
        dataset = CountingDataset({"a": ["x", None]})

        with pytest.raises(UnsupportedDatasetError, match="it reads rows"):
            RowListRuntime().bind(dataset)

        assert dataset.snapshots == 0
