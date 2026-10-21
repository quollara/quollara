"""Accepted numeric and regex declarations have one meaning on every runtime."""

import operator
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest
from hypothesis import event, given
from hypothesis import strategies as st
from support.runtime import compute

from quollara.core import arrow, ir, typecheck
from quollara.core.errors import IRTypeError
from quollara.core.reference import evaluate
from quollara.core.runtime import Plan, Runtime

from .strategies import (
    COLUMNS,
    CROSS_FAMILY_LITERALS,
    PATTERNS,
    cross_family_predicates,
    incomparable,
    tables,
)
from .values import same_rows

_COMPARE = {
    ir.CompareOp.EQ: operator.eq,
    ir.CompareOp.NE: operator.ne,
    ir.CompareOp.LT: operator.lt,
    ir.CompareOp.LE: operator.le,
    ir.CompareOp.GT: operator.gt,
    ir.CompareOp.GE: operator.ge,
}


def assert_predicate(
    runtime: Runtime,
    table: pa.Table,
    expression: ir.Expr,
    expected: list[bool | None],
) -> None:
    """Checks scalar results, counts, and captured rows against explicit values."""
    rows = table.to_pylist()
    resolved = typecheck.resolve(expression, table.schema)
    assert [evaluate(resolved, rows, i) for i in range(len(rows))] == expected
    result = compute(
        runtime,
        table,
        Plan(
            {
                "true": ir.count_where(expression),
                "false": ir.count_where(~expression),
                "null": ir.count_where(expression.is_null()),
            },
            failing_rows={"matched": expression},
        ),
    )
    assert result.errors == {}
    assert result.values == {
        "true": expected.count(True),
        "false": expected.count(False),
        "null": expected.count(None),
    }
    assert result.failing_rows is not None
    captured = arrow.take(
        result.failing_rows.rows, result.failing_rows.indices["matched"]
    )
    assert same_rows(
        captured.to_pylist(),
        [row for row, value in zip(rows, expected, strict=True) if value is True],
    )


@pytest.mark.parametrize(
    ("dtype", "values", "expression", "expected"),
    [
        pytest.param(
            pa.decimal128(5, 2),
            [Decimal("0.00"), Decimal("0.01"), Decimal("0.02"), None],
            ir.col("x").between(0.01, 1),
            [False, True, True, None],
            id="decimal_cent_from_printed_float",
        ),
        pytest.param(
            pa.decimal128(20, 18),
            [Decimal("0.1"), Decimal("0.100000000000000001"), None],
            ir.col("x").eq(0.1),
            [True, False, None],
            id="decimal_does_not_lose_precision_to_float",
        ),
        pytest.param(
            pa.decimal128(20, 18),
            [Decimal("0.1"), Decimal("0.100000000000000001"), None],
            ir.col("x").is_in([0.1, 1]),
            [True, False, None],
            id="membership_reads_each_literal",
        ),
        pytest.param(
            pa.float64(),
            [float(2**53 - 1), float(2**53), float(2**53 + 2), None],
            ir.col("x").le(2**53),
            [True, True, False, None],
            id="float_exact_integer_boundary",
        ),
        pytest.param(
            pa.float64(),
            [float(2**53), float(2**53 + 2), None],
            ir.lit(2**53 + 2).eq(ir.col("x")),
            [False, True, None],
            id="exact_integer_above_boundary_on_left",
        ),
        pytest.param(
            pa.float64(),
            [0.25, 0.5, 0.75, None],
            ir.col("x").eq(Decimal("0.5")),
            [False, True, False, None],
            id="exact_decimal_read_as_float",
        ),
        pytest.param(
            pa.int64(),
            [2**53, 2**53 + 1, 2**53 + 2, None],
            ir.col("x").gt(float(2**53)),
            [False, True, True, None],
            id="whole_float_does_not_round_integer_column",
        ),
        pytest.param(
            pa.int64(),
            [4, 5, 6, None],
            ir.col("x").between(Decimal("5.0"), 6.0),
            [False, True, True, None],
            id="integer_bounds_read_as_whole_numbers",
        ),
    ],
)
def test_numeric_literal_boundaries(
    runtime: Runtime,
    dtype: pa.DataType,
    values: list[Any],
    expression: ir.Expr,
    expected: list[bool | None],
) -> None:
    assert_predicate(
        runtime, pa.table({"x": pa.array(values, dtype)}), expression, expected
    )


@pytest.mark.parametrize("op", list(ir.CompareOp))
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("value", "literal", "read_value"),
    [
        (0.1, 0.1, 0.1),
        (1.0, 1.0000000000000002, 1.0000000000000002),
        (2**24, 2**24 + 1, float(2**24 + 1)),
        (1.0, Decimal.from_float(1.0000000000000002), 1.0000000000000002),
    ],
)
def test_float32_literal_comparisons_preserve_both_operands_exactly(
    runtime: Runtime,
    op: ir.CompareOp,
    reverse: bool,
    value: float,
    literal: int | float | Decimal,
    read_value: float,
) -> None:
    table = pa.table({"x": pa.array([value, None], pa.float32())})
    stored_value = table.column("x")[0].as_py()
    left: ir.Expr = ir.col("x")
    right: ir.Expr = ir.lit(literal)
    expected = _COMPARE[op](stored_value, read_value)
    if reverse:
        left, right = right, left
        expected = _COMPARE[op](read_value, stored_value)
    assert_predicate(runtime, table, ir.Compare(op, left, right), [expected, None])


@pytest.mark.parametrize("kind", ["between", "is_in"])
@pytest.mark.parametrize(
    ("value", "literal"),
    [(0.1, 0.1), (1.0, 1.0000000000000002), (2**24, 2**24 + 1)],
)
def test_float32_bounds_and_memberships_do_not_round_the_literal(
    runtime: Runtime, kind: str, value: float, literal: int | float
) -> None:
    column = ir.col("x")
    predicate = (
        column.between(literal, literal)
        if kind == "between"
        else column.is_in([literal])
    )
    table = pa.table({"x": pa.array([value, None], pa.float32())})
    assert_predicate(runtime, table, predicate, [False, None])


_HALF_MILLISECOND_LATER = [
    (pa.timestamp("ms"), datetime(2026, 1, 1, 12), datetime(2026, 1, 1, 12, 0, 0, 500)),
    (pa.timestamp("s"), datetime(2026, 1, 1, 12), datetime(2026, 1, 1, 12, 0, 0, 500)),
    (
        pa.timestamp("ms", "UTC"),
        datetime(2026, 1, 1, 12, tzinfo=UTC),
        datetime(2026, 1, 1, 7, 0, 0, 500, tzinfo=timezone(timedelta(hours=-5))),
    ),
    (pa.duration("ms"), timedelta(seconds=1), timedelta(seconds=1, microseconds=500)),
    (pa.duration("s"), timedelta(seconds=1), timedelta(seconds=1, microseconds=500)),
]


@pytest.mark.parametrize("op", list(ir.CompareOp))
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(("dtype", "value", "literal"), _HALF_MILLISECOND_LATER)
def test_coarse_times_compare_exactly_with_finer_literals(
    runtime: Runtime,
    op: ir.CompareOp,
    reverse: bool,
    dtype: pa.DataType,
    value: datetime | timedelta,
    literal: datetime | timedelta,
) -> None:
    table = pa.table({"x": pa.array([value, None], dtype)})
    left: ir.Expr = ir.col("x")
    right: ir.Expr = ir.lit(literal)
    expected = _COMPARE[op](value, literal)
    if reverse:
        left, right = right, left
        expected = _COMPARE[op](literal, value)
    assert_predicate(runtime, table, ir.Compare(op, left, right), [expected, None])


@pytest.mark.parametrize("kind", ["between", "is_in"])
@pytest.mark.parametrize(("dtype", "value", "literal"), _HALF_MILLISECOND_LATER)
def test_coarse_time_bounds_and_memberships_do_not_truncate_the_literal(
    runtime: Runtime,
    kind: str,
    dtype: pa.DataType,
    value: datetime | timedelta,
    literal: datetime | timedelta,
) -> None:
    column = ir.col("x")
    predicate = (
        column.between(literal, literal)
        if kind == "between"
        else column.is_in([literal])
    )
    table = pa.table({"x": pa.array([value, None], dtype)})
    assert_predicate(runtime, table, predicate, [False, None])


def test_float32_addition_and_comparison_keep_the_exact_widened_value(
    runtime: Runtime,
) -> None:
    table = pa.table({"x": pa.array([2**24, None], pa.float32())})
    assert_predicate(runtime, table, (ir.col("x") + 1.0).eq(2**24 + 1), [True, None])


def test_scopes_and_evidence_read_the_same_decimal_literal(runtime: Runtime) -> None:
    table = pa.table(
        {
            "x": pa.array(
                [Decimal("0.1"), Decimal("0.100000000000000001"), None],
                pa.decimal128(20, 18),
            )
        }
    )
    predicate = ir.col("x").eq(0.1)
    result = compute(
        runtime,
        table,
        Plan(
            {"rows": ir.row_count(), "matches": ir.count_where(predicate)},
            failing_rows={"matched": predicate},
            scopes={"rows": predicate, "matches": predicate, "matched": predicate},
        ),
    )
    assert result.errors == {}
    assert result.values == {"rows": 1, "matches": 1}
    assert result.failing_rows is not None
    assert result.failing_rows.rows.to_pylist() == [{"x": Decimal("0.1")}]


@pytest.mark.parametrize(
    ("left_type", "right_type", "left", "right", "expected"),
    [
        (pa.int32(), pa.int64(), 2**31 - 1, 2**31, False),
        (pa.int64(), pa.uint64(), 2**53 + 1, 2**53, True),
        (pa.int64(), pa.uint64(), -1, 2**64 - 1, False),
        (pa.float32(), pa.float64(), 1.0, 1.0000000000000002, False),
        (
            pa.decimal128(38, 0),
            pa.decimal128(38, 38),
            Decimal("9" * 38),
            Decimal("0." + "9" * 38),
            True,
        ),
    ],
)
def test_same_family_comparisons_are_exact_across_widths_and_scales(
    runtime: Runtime,
    left_type: pa.DataType,
    right_type: pa.DataType,
    left: Any,
    right: Any,
    expected: bool,
) -> None:
    table = pa.table(
        {"left": pa.array([left], left_type), "right": pa.array([right], right_type)}
    )
    assert_predicate(runtime, table, ir.col("left").gt(ir.col("right")), [expected])


@pytest.mark.parametrize(
    ("pattern", "values", "expected"),
    [
        ("^.$", ["\n", "\r", "\u2028", "\x1f", None], [False, True, True, True, None]),
        ("(?s)^.$", ["\n", "\r", "\u2028"], [True, True, True]),
        (
            "(?m)^A$",
            ["A\nB", "B\nA", "A\rB", "A\u2028B", "A\r", "A\u2028", None],
            [True, True, False, False, False, False, None],
        ),
        (
            "(?m:^A$)",
            ["A\nB", "B\nA", "A\rB", "A\u2028B"],
            [True, True, False, False],
        ),
        (
            "(?m)(?-m:^A$)",
            ["A", "A\n", "B\nA"],
            [True, False, False],
        ),
        ("^A{0,2}$", ["", "AA", "AAA", "AA\n"], [True, True, False, False]),
        ("^[0-9]+$", ["12", "١٢", "²", None], [True, False, False, None]),
        (
            "^[A-Za-z0-9_]+$",
            ["m2", "m²", "A\u0301", "é", "A_1"],
            [True, False, False, False, True],
        ),
        (
            r"^[^ \t\r\n](.*[^ \t\r\n])?$",
            ["Bistro\x1f", "Bistro ", " Bistro", "Bistro\r"],
            [True, False, False, False],
        ),
    ],
)
def test_explicit_regex_meanings(
    runtime: Runtime,
    pattern: str,
    values: list[str | None],
    expected: list[bool | None],
) -> None:
    assert_predicate(
        runtime, pa.table({"x": values}), ir.col("x").matches(pattern), expected
    )


@pytest.mark.parametrize("pair", sorted(CROSS_FAMILY_LITERALS))
@given(table=tables(), data=st.data())
def test_every_cross_family_literal_strategy_reaches_the_runtime(
    runtime: Runtime, pair: tuple[str, str], table: pa.Table, data: st.DataObject
) -> None:
    predicate = data.draw(cross_family_predicates(pair))
    literals = [node for node in ir.walk(predicate) if isinstance(node, ir.Lit)]
    assert literals
    target_family = typecheck.family_of(table.schema.field(pair[0]).type)
    assert all(
        typecheck.literal_family(node.value) != target_family for node in literals
    )
    event(f"cross-family {pair[1]} to {pair[0]}: {type(predicate).__name__}")
    resolved = typecheck.resolve(predicate, table.schema)
    rows = table.to_pylist()
    expected = [evaluate(resolved, rows, i) for i in range(len(rows))]
    assert_predicate(runtime, table, predicate, expected)


@pytest.mark.parametrize("pattern", PATTERNS)
@given(values=st.lists(st.none() | COLUMNS["str"][1], max_size=6))
def test_every_generated_pattern_reaches_the_runtime(
    runtime: Runtime, pattern: str, values: list[str | None]
) -> None:
    table = pa.table({"x": pa.array(values, pa.string())})
    predicate = ir.col("x").matches(pattern)
    rows = table.to_pylist()
    expected = [evaluate(predicate, rows, i) for i in range(len(rows))]
    event(f"pattern {pattern!r}")
    assert_predicate(runtime, table, predicate, expected)


@given(table=tables(), expression=incomparable())
def test_incomparable_generator_never_draws_an_accepted_literal(
    table: pa.Table, expression: ir.Expr
) -> None:
    with pytest.raises(IRTypeError):
        typecheck.check(expression, table.schema)
