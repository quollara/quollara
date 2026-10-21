"""Calendar and arithmetic checks agree with independent scalar semantics."""

import math
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest
from hypothesis import given
from hypothesis import strategies as st
from support.runtime import compute

import quollara as qa
from quollara.core import arrow, ir
from quollara.core.reference import aggregate, evaluate
from quollara.core.runtime import Plan, Runtime

from .values import same


def assert_expression(
    runtime: Runtime, table: pa.Table, expr: ir.Expr, expected: list[Any]
) -> None:
    rows = table.to_pylist()
    assert all(same(evaluate(expr, rows, i), v) for i, v in enumerate(expected))
    table = table.append_column("_test_id", pa.array(range(len(rows)), pa.int64()))
    metrics = {str(i): ir.minimum(expr) for i in range(len(rows))}
    result = compute(
        runtime,
        table,
        Plan(
            metrics, scopes={str(i): ir.col("_test_id").eq(i) for i in range(len(rows))}
        ),
    )
    assert result.errors == {}
    assert all(same(result.values[str(i)], v) for i, v in enumerate(expected))


@pytest.mark.parametrize(
    "dtype",
    [
        pa.string(),
        pa.large_string(),
        pa.string_view(),
        pa.dictionary(pa.int32(), pa.string()),
    ],
)
def test_calendar_dates_are_validated_without_hiding_bad_values(
    runtime: Runtime, dtype: pa.DataType
) -> None:
    values = [
        "2024-02-29",
        "2023-02-29",
        "1900-02-29",
        "2000-02-29",
        "0001-01-01",
        "9999-12-31",
        "0000-01-01",
        "2025-04-31",
        "2025-13-01",
        "2025-01-00",
        "2025-1-01",
        "2025-01-1",
        "２０２５-01-01",  # noqa: RUF001 - non-ASCII digits are invalid
        "2025-01-01\n",
        " 2025-01-01",
        "2025-01-01T00:00:00",
        "",
        None,
    ]
    expected = [
        True,
        False,
        False,
        True,
        True,
        True,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        None,
    ]
    table = pa.table({"date": pa.array(values, dtype)})
    expr = ir.col("date").is_valid_date()
    assert_expression(runtime, table, expr, expected)
    result = compute(
        runtime,
        table,
        Plan(
            {"valid": ir.count_where(expr), "missing": ir.count_where(expr.is_null())},
            failing_rows={"invalid": ~expr},
        ),
    )
    assert result.values == {"valid": 4, "missing": 1}
    assert result.failing_rows is not None
    failing = arrow.take(
        result.failing_rows.rows, result.failing_rows.indices["invalid"]
    )
    assert failing.column("date").to_pylist() == [
        v for v, ok in zip(values, expected, strict=True) if ok is False
    ]


@given(value=st.dates())
def test_calendar_validity_accepts_the_python_date_domain(
    runtime: Runtime, value: Any
) -> None:
    table = pa.table({"date": [value.isoformat()]})
    result = compute(
        runtime, table, Plan({"valid": ir.count_where(ir.col("date").is_valid_date())})
    )
    assert result.errors == {}
    assert result.values == {"valid": 1}


@pytest.mark.parametrize("dtype", [pa.int8(), pa.int16(), pa.int32(), pa.int64()])
def test_integer_addition_widens_before_computation(
    runtime: Runtime, dtype: pa.DataType
) -> None:
    table = pa.table(
        {
            "a": pa.array([127, -128, 0, None], dtype),
            "b": pa.array([127, -128, 1, 1], dtype),
        }
    )
    assert_expression(runtime, table, ir.col("a") + ir.col("b"), [254, -256, 1, None])


def test_integer_addition_is_exact_above_float_precision(runtime: Runtime) -> None:
    table = pa.table({"a": [2**53, 2**63 - 2, -(2**63), None], "b": [1, 1, 0, 1]})
    assert_expression(
        runtime,
        table,
        ir.col("a") + ir.col("b"),
        [2**53 + 1, 2**63 - 1, -(2**63), None],
    )


def test_decimal_addition_is_exact_and_widens_before_computation(
    runtime: Runtime,
) -> None:
    dtype = pa.decimal128(37, 2)
    table = pa.table(
        {
            "a": pa.array(
                [
                    Decimal("99999999999999999999999999999999999.99"),
                    Decimal("81.10"),
                    None,
                ],
                dtype,
            ),
            "b": pa.array([Decimal("0.01"), Decimal("0.20"), Decimal("1.00")], dtype),
        }
    )
    assert_expression(
        runtime,
        table,
        ir.col("a") + ir.col("b"),
        [Decimal("100000000000000000000000000000000000.00"), Decimal("81.30"), None],
    )


def test_decimal_literals_and_nested_additions(runtime: Runtime) -> None:
    table = pa.table({"a": pa.array([Decimal("99.99"), None], pa.decimal128(4, 2))})
    assert_expression(
        runtime,
        table,
        (ir.col("a") + Decimal("0.01")) + Decimal("1.00"),
        [Decimal("101.00"), None],
    )


def test_float_addition_uses_double_precision_and_ieee_special_values(
    runtime: Runtime,
) -> None:
    table = pa.table(
        {
            "a": pa.array([2**24, 1, None], pa.float32()),
            "b": pa.array([1, 0.5, 1], pa.float64()),
        }
    )
    assert_expression(
        runtime, table, ir.col("a") + ir.col("b"), [2**24 + 1.0, 1.5, None]
    )
    special = pa.table(
        {"a": [math.nan, math.inf, math.inf, 1e308], "b": [1.0, 1.0, -math.inf, 1e308]}
    )
    assert_expression(
        runtime,
        special,
        ir.col("a") + ir.col("b"),
        [math.nan, math.inf, math.nan, math.inf],
    )


def test_count_true_counts_fifty_categories_and_ignores_nulls(runtime: Runtime) -> None:
    table = pa.table({f"c{i}": [True, i % 2 == 0, None, False] for i in range(50)})
    expr = ir.count_true(*(ir.col(c) for c in table.column_names))
    assert_expression(runtime, table, expr, [50, 25, 0, 0])


@pytest.mark.parametrize("rows", [0, 1, 3])
@pytest.mark.parametrize(
    "expr",
    [
        ir.lit(False),
        ir.is_duplicated(ir.lit(1)),
        ir.is_duplicated(ir.is_duplicated(ir.lit(1))),
        ir.count_true(ir.is_duplicated(ir.lit(1)), ir.lit(True)),
        ir.count_true(ir.is_duplicated(ir.lit(1))) + 1,
        ir.is_duplicated(ir.lit(1)) & ir.lit(True),
        ir.count_true(),
        ir.count_true(ir.lit(True), ir.lit(False)),
        ir.lit(1) + 1,
        ir.lit("2024-02-29").is_valid_date(),
    ],
)
def test_constant_row_expressions_have_the_tables_cardinality(
    runtime: Runtime, rows: int, expr: ir.Expr
) -> None:
    table = pa.table({"id": pa.array(range(rows), pa.int64())})
    metrics = {
        "count": ir.count(expr),
        "min": ir.minimum(expr),
        "unique": ir.n_unique(expr),
    }
    result = compute(
        runtime, table, Plan(metrics, failing_rows={"all": expr.is_not_null()})
    )
    assert result.errors == {}
    assert result.values == {
        name: aggregate(metric, table.to_pylist()) for name, metric in metrics.items()
    }
    assert result.failing_rows is not None
    assert result.failing_rows.indices["all"].to_pylist() == list(range(rows))


@pytest.mark.parametrize(
    "dtype", [pa.null(), pa.int64(), pa.float64(), pa.decimal128(10, 2)]
)
def test_null_only_and_empty_additions(runtime: Runtime, dtype: pa.DataType) -> None:
    for rows in [0, 2]:
        table = pa.table(
            {"a": pa.array([None] * rows, dtype), "b": pa.array([None] * rows, dtype)}
        )
        expr = ir.col("a") + ir.col("b")
        result = compute(
            runtime,
            table,
            Plan(
                {
                    "count": ir.count(expr),
                    "min": ir.minimum(expr),
                    "missing": ir.count_where(expr.is_null()),
                }
            ),
        )
        assert result.errors == {}
        assert result.values == {"count": 0, "min": None, "missing": rows}


def test_overflow_is_isolated_from_unrelated_metrics_and_evidence(
    runtime: Runtime,
) -> None:
    table = pa.table({"a": [2**63 - 1, 0], "b": [1, 1], "name": [None, "ok"]})
    condition = (ir.col("a") + ir.col("b")).gt(0)
    result = compute(
        runtime,
        table,
        Plan(
            {
                "arithmetic": ir.count_where(condition),
                "rows": ir.row_count(),
                "names": ir.count(ir.col("name")),
            },
            failing_rows={
                "bad_arithmetic": ~condition,
                "missing_name": ir.col("name").is_null(),
            },
        ),
    )
    assert result.values == {"rows": 2, "names": 1}
    assert set(result.errors) == {"arithmetic", "bad_arithmetic"}
    assert all(
        "add result does not fit signed Int64" in message
        for message in result.errors.values()
    )
    assert result.failing_rows is not None
    assert set(result.failing_rows.indices) == {"missing_name"}
    assert result.failing_rows.rows.column("name").to_pylist() == [None]


def test_overflow_in_scope_is_isolated_to_the_keys_it_limits(runtime: Runtime) -> None:
    table = pa.table({"a": [2**63 - 1]})
    result = compute(
        runtime,
        table,
        Plan(
            {"scoped": ir.row_count(), "whole": ir.row_count()},
            failing_rows={"scoped_rows": ir.col("a").is_not_null()},
            scopes=dict.fromkeys(["scoped", "scoped_rows"], (ir.col("a") + 1).gt(0)),
        ),
    )
    assert result.values == {"whole": 1}
    assert set(result.errors) == {"scoped", "scoped_rows"}
    assert all(message.startswith("where=:") for message in result.errors.values())


def test_dates_arithmetic_and_category_counts_work_with_existing_rules() -> None:
    table = pa.table(
        {
            "date": ["2024-02-29", "2025-02-29", None],
            "current": [85, 81, 2],
            "proactive": [64, 80, 2],
            "reactive": [0, 1, 0],
            "area_count": [1, 1, 0],
            "area": ["3", "N/A", None],
        }
    )
    failures = qa.export.Memory()
    result = qa.run(
        qa.Suite(
            "row expressions",
            dataset=qa.sources.InMemory(table),
            checks=[
                qa.rules.Satisfies(ir.col("date").is_valid_date(), name="dates"),
                qa.rules.Satisfies(
                    ir.col("current").eq(ir.col("proactive") + ir.col("reactive")),
                    name="scores",
                ),
                qa.rules.Satisfies(
                    ir.col("area_count").eq(
                        ir.count_true(ir.col("area").is_in(["0", "1", "2", "3"]))
                    ),
                    name="areas",
                ),
            ],
        ),
        failing_rows=failures,
    )
    assert [check.status for check in result.checks] == [qa.Status.FAILED] * 3
    assert [check.failing_count for check in result.checks] == [1, 1, 1]
    assert result.checks[0].skipped == 1


@pytest.mark.parametrize(("value", "step"), [(2**63 - 1, 1), (-(2**63), -1)])
def test_integer_overflow_and_underflow_never_wrap(
    runtime: Runtime, value: int, step: int
) -> None:
    table = pa.table({"a": [value]})
    expr = (ir.col("a") + step) + (-step)
    result = compute(runtime, table, Plan({"value": ir.minimum(expr)}))
    assert not result.values
    assert "add result does not fit signed Int64" in result.errors["value"]


def test_scope_excludes_overflow_outside_the_checks_rows(runtime: Runtime) -> None:
    table = pa.table({"a": [2**63 - 1, 0], "in_scope": [False, True]})
    expr = (ir.col("a") + 1).eq(1)
    result = compute(
        runtime,
        table,
        Plan(
            {"valid": ir.count_where(expr)},
            failing_rows={"invalid": ~expr},
            scopes=dict.fromkeys(["valid", "invalid"], ir.col("in_scope")),
        ),
    )
    assert result.values == {"valid": 1}
    assert result.errors == {}
    assert result.failing_rows is not None
    assert result.failing_rows.rows.num_rows == 0


def test_one_overflowing_rule_preserves_other_rule_outcomes() -> None:
    failures = qa.export.Memory()
    result = qa.run(
        qa.Suite(
            "integer overflow",
            dataset=qa.sources.InMemory({"a": [2**63 - 1, 0], "name": [None, "ok"]}),
            checks=[
                qa.rules.Satisfies((ir.col("a") + 1).gt(0), name="sum"),
                qa.rules.NotNull("a"),
                qa.rules.NotNull("name"),
            ],
        ),
        failing_rows=failures,
    )
    assert [check.status for check in result.checks] == [
        qa.Status.ERROR,
        qa.Status.PASSED,
        qa.Status.FAILED,
    ]
    assert result.checks[2].failing_count == 1
    assert result.checks[0].error is not None
    assert "signed Int64" in result.checks[0].error


def test_zero_evidence_limit_still_validates_scopes_and_predicates(
    runtime: Runtime,
) -> None:
    table = pa.table({"a": [2**63 - 1, 0], "unknown": [None, None]})
    overflow = (ir.col("a") + 1).gt(0)
    result = compute(
        runtime,
        table,
        Plan(
            {},
            failing_rows={
                "bad_scope": ir.col("a").gt(0),
                "bad_predicate": overflow,
                "healthy": ir.lit(True),
                "safe_subset": overflow,
                "unknown": ir.col("unknown"),
            },
            failing_rows_limit=0,
            scopes={"bad_scope": overflow, "safe_subset": ir.col("a").eq(0)},
        ),
    )
    assert result.row_count == 2
    assert result.values == {}
    assert set(result.errors) == {"bad_scope", "bad_predicate"}
    assert result.errors["bad_scope"].startswith("where=:")
    assert all("signed Int64" in message for message in result.errors.values())
    assert result.failing_rows is not None
    assert result.failing_rows.rows.schema == table.schema
    assert result.failing_rows.rows.num_rows == 0
    assert {
        key: value.to_pylist() for key, value in result.failing_rows.indices.items()
    } == {"healthy": [], "safe_subset": [], "unknown": []}


def test_zero_evidence_limit_validates_without_inventing_rows_on_empty_input(
    runtime: Runtime,
) -> None:
    table = pa.table({"a": pa.array([], pa.int64())})
    condition = (ir.col("a") + 1).gt(0)
    result = compute(
        runtime,
        table,
        Plan(
            {},
            failing_rows={"empty": condition},
            failing_rows_limit=0,
            scopes={"empty": condition},
        ),
    )
    assert result.row_count == 0
    assert result.errors == {}
    assert result.failing_rows is not None
    assert result.failing_rows.rows.schema == table.schema
    assert result.failing_rows.rows.num_rows == 0
    assert result.failing_rows.indices["empty"].to_pylist() == []


@pytest.mark.parametrize("scope_failure", [False, True])
def test_zero_limit_error_is_detected_without_another_failed_query(
    runtime: Runtime, scope_failure: bool
) -> None:
    table = pa.table({"a": [2**63 - 1, 0]})
    overflow = (ir.col("a") + 1).gt(0)
    result = compute(
        runtime,
        table,
        Plan(
            {},
            failing_rows={"bad": ir.lit(True) if scope_failure else overflow},
            failing_rows_limit=0,
            scopes={"bad": overflow} if scope_failure else {},
        ),
    )
    assert set(result.errors) == {"bad"}
    assert "signed Int64" in result.errors["bad"]
    assert result.errors["bad"].startswith("where=:") is scope_failure
    assert result.failing_rows is not None
    assert result.failing_rows.indices == {}


@pytest.mark.parametrize("applies_to", [0, 1, 2])
def test_constant_expressions_use_the_scoped_row_count(
    runtime: Runtime, applies_to: int
) -> None:
    table = pa.table({"id": [0, 1, 2]})
    scope = ir.col("id").lt(applies_to)
    metrics = {
        "count": ir.count_where(ir.lit(True)),
        "duplicated": ir.count_where(ir.is_duplicated(ir.lit(1))),
        "minimum": ir.minimum(ir.count_true(ir.lit(True))),
    }
    result = compute(
        runtime,
        table,
        Plan(
            metrics,
            failing_rows={"all": ir.lit(True)},
            scopes=dict.fromkeys([*metrics, "all"], scope),
        ),
    )
    assert result.errors == {}
    assert result.values == {
        "count": applies_to,
        "duplicated": applies_to if applies_to > 1 else 0,
        "minimum": 1 if applies_to else None,
    }
    assert result.failing_rows is not None
    assert result.failing_rows.rows.column("id").to_pylist() == list(range(applies_to))


def test_constant_addition_does_not_execute_on_empty_input(runtime: Runtime) -> None:
    table = pa.table({"id": pa.array([], pa.int64())})
    expr = ir.lit(2**63 - 1) + 1
    result = compute(
        runtime,
        table,
        Plan(
            {"count": ir.count(expr), "minimum": ir.minimum(expr)},
            failing_rows={"bad": expr.gt(0)},
        ),
    )
    assert result.errors == {}
    assert result.values == {"count": 0, "minimum": None}
    assert result.failing_rows is not None
    assert result.failing_rows.rows.num_rows == 0


def test_constant_addition_still_reports_overflow_on_real_rows(
    runtime: Runtime,
) -> None:
    table = pa.table({"id": [1]})
    result = compute(runtime, table, Plan({"value": ir.minimum(ir.lit(2**63 - 1) + 1)}))
    assert set(result.errors) == {"value"}
    assert "signed Int64" in result.errors["value"]
