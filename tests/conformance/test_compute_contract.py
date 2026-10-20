"""How every runtime computes on a table, and what it does with bad metrics."""

from dataclasses import dataclass

import polars as pl
import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.runtime import Plan, Runtime
from quollara.sources import InMemory

LICENCES = pa.table(
    {
        "Licence No.": ["B02-4741962", None, "B02-4807677"],
        "Ward": [5, 25, None],
        "Active": [True, None, False],
    }
)

ROWS = ir.row_count()


@dataclass(frozen=True, slots=True)
class Unknown(ir.Expr):
    """An IR node no runtime translates."""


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
    # Arrow exported by Polars uses view types that pyarrow cannot take from.
    frame = pl.DataFrame({"tags": [["a"], None], "s": ["a", None]})
    table = InMemory(frame).snapshot().table
    plan = Plan(metrics={}, failing_rows={"null_s": ir.col("s").is_null()})

    failing = runtime.compute(table, plan).failing_rows

    assert failing is not None
    assert failing.rows.schema == table.schema
    assert failing.rows.to_pylist() == [{"tags": None, "s": None}]


def test_failing_rows_match_the_count_where_simplification_would_differ(
    runtime: Runtime,
) -> None:
    # Regression for acceptance finding B6: Polars simplifies x & ~x to false
    # when it filters on the expression, but it is null where x is null.
    active = ir.col("Active")
    condition = (active & ~active).is_null()
    plan = Plan(
        metrics={"count": ir.count_where(condition)},
        failing_rows={"failing": condition},
    )

    result = runtime.compute(LICENCES, plan)

    # Active is [True, None, False]: only the second row has a null condition.
    assert result.values == {"count": 1}
    assert result.failing_rows is not None
    assert result.failing_rows.rows.column("Ward").to_pylist() == [25]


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


def test_a_plan_entry_that_is_not_ir_is_its_own_error(runtime: Runtime) -> None:
    # Suites reject these; a plan built by hand can still hold anything.
    plan = Plan(
        metrics={"rows": ROWS, "not_ir": False},  # type: ignore[dict-item]
        failing_rows={"bad_condition": False},  # type: ignore[dict-item]
    )

    result = runtime.compute(LICENCES, plan)

    assert result.values == {"rows": 3}
    assert set(result.errors) == {"not_ir", "bad_condition"}
    assert result.errors["bad_condition"].startswith("could not type-check: TypeError")


def test_a_scope_counts_duplicates_among_its_own_rows(runtime: Runtime) -> None:
    table = pa.table(
        {"sku": ["A", "A", "B", "B"], "status": ["paid", "new", "paid", "paid"]}
    )
    paid = ir.col("status").eq("paid")
    duplicated = ir.count_where(ir.is_duplicated(ir.col("sku")))
    plan = Plan(metrics={"all": duplicated, "paid": duplicated}, scopes={"paid": paid})

    result = runtime.compute(table, plan)

    # Across all rows both pairs repeat; among paid rows only B does.
    assert result.values == {"all": 4, "paid": 2}


def test_a_row_its_scope_cannot_decide_is_left_out(runtime: Runtime) -> None:
    plan = Plan(metrics={"rows": ROWS}, scopes={"rows": ir.col("Active")})

    result = runtime.compute(LICENCES, plan)

    # Active is [True, None, False]: only the first row is in scope.
    assert result.values == {"rows": 1}


def test_scoped_failing_rows_are_positions_in_the_whole_table(runtime: Runtime) -> None:
    plan = Plan(
        metrics={},
        failing_rows={"no_licence": ir.col("Licence No.").is_null()},
        scopes={"no_licence": ir.col("Ward").ge(10)},
    )

    result = runtime.compute(LICENCES, plan)

    failing = result.failing_rows
    assert failing is not None
    assert failing.rows.column("Ward").to_pylist() == [25]
    assert failing.indices["no_licence"].to_pylist() == [0]


@pytest.mark.parametrize(
    ("scope", "message"),
    [
        (ir.col("Ward"), "where= expects a boolean, but col('Ward') is int64"),
        (ir.col("nope").is_null(), "where=: column 'nope' not found"),
        (
            ir.col("Ward").matches("^1"),
            "where=: matches expects a string, but col('Ward') is int64",
        ),
    ],
    ids=["not-boolean", "missing-column", "ill-typed"],
)
def test_a_scope_that_cannot_be_computed_is_the_error_of_its_keys(
    runtime: Runtime, scope: ir.Expr, message: str
) -> None:
    plan = Plan(
        metrics={"scoped": ROWS, "whole": ROWS},
        failing_rows={"condition": ir.col("Ward").is_null()},
        scopes={"scoped": scope, "condition": scope},
    )

    result = runtime.compute(LICENCES, plan)

    assert result.values == {"whole": 3}
    assert result.errors == {"scoped": message, "condition": message}


def test_a_scope_keeps_its_null_rows_where_simplification_would_drop_them(
    runtime: Runtime,
) -> None:
    # Regression for acceptance finding B6: Polars simplifies x & ~x to false
    # when it filters on the expression, but it is null where x is null. A
    # row count alone would not show it: Polars turns filter-then-count into
    # a sum of the condition, so a column is counted too.
    active = ir.col("Active")
    scope = (active & ~active).is_null()
    plan = Plan(
        metrics={"rows": ROWS, "wards": ir.count(ir.col("Ward"))},
        failing_rows={"any": ir.col("Ward").is_not_null()},
        scopes={"rows": scope, "wards": scope, "any": scope},
    )

    result = runtime.compute(LICENCES, plan)

    # Only the second row, where Active is missing, is in scope; Ward is 25.
    assert result.values == {"rows": 1, "wards": 1}
    assert result.failing_rows is not None
    assert result.failing_rows.rows.column("Ward").to_pylist() == [25]


def test_a_scope_must_name_a_key_of_the_plan() -> None:
    with pytest.raises(ValueError, match="neither metrics nor conditions"):
        Plan(metrics={"rows": ROWS}, scopes={"other": ir.col("Active")})
