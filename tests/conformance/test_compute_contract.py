"""How every runtime must behave when metrics or datasets cannot be used."""

from dataclasses import dataclass

import polars as pl
import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.errors import SourceError
from quollara.core.runtime import Plan, Runtime
from quollara.sources import InMemory

LICENCES = InMemory(
    {
        "Licence No.": ["B02-4741962", None, "B02-4807677"],
        "Ward": [5, 25, None],
        "Active": [True, None, False],
    },
    name="licences",
)

ROWS = ir.row_count()


@dataclass(frozen=True, slots=True)
class Unknown(ir.Expr):
    """An IR node no runtime translates."""


class FailingDataset:
    """Dataset whose read raises the given exception."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    @property
    def name(self) -> str:
        return "failing"

    def read(self) -> pa.RecordBatchReader:
        raise self.error


def test_row_count_is_reported_for_an_empty_plan(runtime: Runtime) -> None:
    result = runtime.compute(LICENCES, Plan(metrics={}))

    assert result.row_count == 3
    assert result.values == {}
    assert result.errors == {}


@pytest.mark.parametrize(
    ("bad_metric", "message"),
    [
        pytest.param(
            ir.count(ir.col("Licence Number")),
            "column 'Licence Number' not found",
            id="missing_column",
        ),
        pytest.param(
            ir.count_where(ir.col("Ward").is_null() & ir.col("Phone").is_null()),
            "column 'Phone' not found",
            id="missing_column_nested",
        ),
        pytest.param(
            ir.count_where(ir.col("Ward")),
            "count_where expects a boolean, but col('Ward') is int64",
            id="integer_predicate",
        ),
        pytest.param(
            ir.count_where(~ir.col("Ward")),
            "~ expects a boolean, but col('Ward') is int64",
            id="not_on_integer",
        ),
        pytest.param(
            ir.count_where(ir.col("Active") & ir.col("Ward")),
            "& expects a boolean, but col('Ward') is int64",
            id="and_with_integer",
        ),
        pytest.param(
            ir.count_where(ir.col("Ward").ge("1")),
            "ge cannot compare col('Ward') (int64) with '1' (string)",
            id="incomparable",
        ),
        pytest.param(
            ir.count_where(ir.col("Ward").matches("^5")),
            "matches expects a string, but col('Ward') is int64",
            id="matches_on_integer",
        ),
        pytest.param(
            ir.count_where(Unknown()),
            "IR node 'Unknown' has no type rule",
            id="node_without_type_rule",
        ),
    ],
)
def test_invalid_metric_is_an_error_and_others_still_compute(
    runtime: Runtime, bad_metric: ir.Agg, message: str
) -> None:
    plan = Plan(metrics={"bad": bad_metric, "rows": ROWS})

    result = runtime.compute(LICENCES, plan)

    assert result.values == {"rows": 3}
    assert result.errors == {"bad": message}


def test_every_plan_key_is_either_a_value_or_an_error(runtime: Runtime) -> None:
    plan = Plan(
        metrics={
            "ok_rows": ROWS,
            "ok_nulls": ir.count_where(ir.col("Ward").is_null()),
            "missing": ir.count(ir.col("nope")),
            "not_boolean": ir.count_where(ir.col("Ward")),
        }
    )

    result = runtime.compute(LICENCES, plan)

    assert set(result.values) == {"ok_rows", "ok_nulls"}
    assert set(result.errors) == {"missing", "not_boolean"}


def test_runtime_does_not_support_unknown_nodes(runtime: Runtime) -> None:
    assert not runtime.supports(Unknown)


def test_source_errors_propagate_unchanged(runtime: Runtime) -> None:
    error = SourceError("connection refused")

    with pytest.raises(SourceError) as excinfo:
        runtime.compute(FailingDataset(error), Plan(metrics={"rows": ROWS}))

    assert excinfo.value is error


def test_other_read_failures_surface_as_source_errors(runtime: Runtime) -> None:
    error = OSError("disk unavailable")

    with pytest.raises(SourceError, match="failing") as excinfo:
        runtime.compute(FailingDataset(error), Plan(metrics={"rows": ROWS}))

    assert excinfo.value.__cause__ is error


def test_failing_rows_are_captured_once_with_the_source_schema(
    runtime: Runtime,
) -> None:
    plan = Plan(
        metrics={"rows": ROWS},
        failing_rows={
            "licence": ir.col("Licence No.").is_null(),
            "ward": ir.col("Ward").ge(25),
            "ill_typed": ir.col("Ward"),
        },
    )

    result = runtime.compute(LICENCES, plan)

    failing = result.failing_rows
    assert failing is not None
    assert failing.rows.to_pylist() == [
        {"Licence No.": None, "Ward": 25, "Active": None}
    ]
    assert {k: v.to_pylist() for k, v in failing.indices.items()} == {
        "licence": [0],
        "ward": [0],
    }
    assert result.errors == {
        "ill_typed": "failing_rows expects a boolean, but col('Ward') is int64"
    }
    assert result.values == {"rows": 3}


def test_failing_rows_keep_polars_sourced_types(runtime: Runtime) -> None:
    frame = pl.DataFrame({"tags": [["a"], None], "s": ["a", None]})
    dataset = InMemory(frame)
    source_schema = dataset.read().schema
    plan = Plan(metrics={}, failing_rows={"null_s": ir.col("s").is_null()})

    failing = runtime.compute(dataset, plan).failing_rows

    assert failing is not None
    assert failing.rows.schema == source_schema
    assert failing.rows.to_pylist() == [{"tags": None, "s": None}]


def test_failing_rows_limit_zero_captures_nothing(runtime: Runtime) -> None:
    plan = Plan(
        metrics={},
        failing_rows={"licence": ir.col("Licence No.").is_null()},
        failing_rows_limit=0,
    )

    failing = runtime.compute(LICENCES, plan).failing_rows

    assert failing is not None
    assert failing.rows.num_rows == 0
    assert failing.indices["licence"].to_pylist() == []


def test_no_failing_rows_requested_means_none_captured(runtime: Runtime) -> None:
    assert runtime.compute(LICENCES, Plan(metrics={"rows": ROWS})).failing_rows is None
