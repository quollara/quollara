from __future__ import annotations

import math
import operator
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest
from hypothesis import event, given
from hypothesis import strategies as st
from support.errors import typed
from support.runtime import NativeRuntime, compute

from quollara.core import arrow, ir, typecheck
from quollara.core.errors import ErrorType
from quollara.core.reference import aggregate, evaluate
from quollara.core.runtime import Plan, Runtime

from .strategies import (
    COLUMNS,
    CROSS_FAMILY_LITERALS,
    PATTERNS,
    cross_family_predicates,
    tables,
)
from .values import same, same_rows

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


class TestIsNull:
    @pytest.mark.parametrize(
        ("values", "expected"),
        [
            (
                pa.array([None, math.nan, 0.0, math.inf, -math.inf], pa.float32()),
                [True, True, False, False, False],
            ),
            (pa.array([None, 0.0, 1.5], pa.float64()), [True, False, False]),
            (pa.array([None, "NaN", ""]), [True, False, False]),
            (pa.array([None, 0, -999]), [True, False, False]),
        ],
        ids=["float32", "finite_float64", "text", "integer"],
    )
    def test_nan_policy_depends_on_the_operand_type(
        self, runtime: Runtime, values: pa.Array[Any], expected: list[bool | None]
    ) -> None:
        assert_predicate(
            runtime,
            pa.table({"x": values}),
            ir.IsNull(ir.col("x"), nan_is_missing=True),
            expected,
        )


class TestComparisons:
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
        self,
        runtime: Runtime,
        dtype: pa.DataType,
        values: list[Any],
        expression: ir.Expr,
        expected: list[bool | None],
    ) -> None:
        assert_predicate(
            runtime, pa.table({"x": pa.array(values, dtype)}), expression, expected
        )

    @pytest.mark.parametrize(
        ("value", "expression", "expected"),
        [
            pytest.param(1.0, ir.lit(1.0).eq(ir.col("x")), True, id="eq"),
            pytest.param(1.0, ir.lit(0.0).lt(ir.col("x")), True, id="lt"),
            pytest.param(1.0, ir.lit(1.0).ne(ir.col("x")), False, id="ne"),
            pytest.param(None, ir.lit(1.0).eq(ir.col("x")), None, id="missing"),
        ],
    )
    def test_literal_on_the_left_reads_every_row_of_single_row_batches(
        self,
        runtime: Runtime,
        value: float | None,
        expression: ir.Expr,
        expected: bool | None,
    ) -> None:
        # Polars before 2.2.0 gave as few values as it had threads, not one per
        # row, for a literal compared with a column whose rows all hold one
        # value, or are all missing, in single-row chunks.
        table = pa.table({"x": pa.array([value] * 39, pa.float64())})
        batches = pa.Table.from_batches(table.to_batches(max_chunksize=1))
        assert_predicate(runtime, batches, expression, [expected] * 39)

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
        self,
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
        self, runtime: Runtime, kind: str, value: float, literal: int | float
    ) -> None:
        column = ir.col("x")
        predicate = (
            column.between(literal, literal)
            if kind == "between"
            else column.is_in([literal])
        )
        table = pa.table({"x": pa.array([value, None], pa.float32())})
        assert_predicate(runtime, table, predicate, [False, None])

    @pytest.mark.parametrize("op", list(ir.CompareOp))
    @pytest.mark.parametrize("reverse", [False, True])
    @pytest.mark.parametrize(("dtype", "value", "literal"), _HALF_MILLISECOND_LATER)
    def test_coarse_times_compare_exactly_with_finer_literals(
        self,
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
        self,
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
        self,
        runtime: Runtime,
        left_type: pa.DataType,
        right_type: pa.DataType,
        left: Any,
        right: Any,
        expected: bool,
    ) -> None:
        table = pa.table(
            {
                "left": pa.array([left], left_type),
                "right": pa.array([right], right_type),
            }
        )
        assert_predicate(runtime, table, ir.col("left").gt(ir.col("right")), [expected])

    @pytest.mark.parametrize("pair", sorted(CROSS_FAMILY_LITERALS))
    @given(data=st.data())
    def test_every_cross_family_literal_strategy_reaches_the_runtime(
        self, runtime: Runtime, pair: tuple[str, str], data: st.DataObject
    ) -> None:
        table = data.draw(tables([pair[0]]))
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


class TestNear:
    @pytest.mark.parametrize("dtype", [pa.float32(), pa.float64()])
    def test_tolerance_truth_table_includes_nonfinite_and_missing_values(
        self, runtime: Runtime, dtype: pa.DataType
    ) -> None:
        table = pa.table(
            {
                "left": pa.array(
                    [1, 1, 1, 1, math.nan, math.nan, math.inf, math.inf, None, 1, None],
                    dtype,
                ),
                "right": pa.array(
                    [1, 1.5, 0.5, 2, math.nan, 1, math.inf, -math.inf, 1, None, None],
                    pa.float64(),
                ),
            }
        )
        assert_predicate(
            runtime,
            table,
            ir.col("left").near(ir.col("right"), within=0.5),
            [True, True, True, False, True, False, True, False, None, None, None],
        )

    def test_a_zero_tolerance_still_allows_float_rounding(
        self, runtime: Runtime
    ) -> None:
        # 0.1 + 0.2 is stored one rounding step above 0.3; .eq() compares
        # exactly, near never lets rounding alone decide.
        table = pa.table(
            {
                "left": [0.1 + 0.2, 0.3, 0.31, math.nan, math.inf, None],
                "right": [0.3, 0.3, 0.3, math.nan, math.inf, 0.3],
            }
        )
        assert_predicate(
            runtime,
            table,
            ir.col("left").near(ir.col("right"), within=0),
            [True, True, False, True, True, None],
        )

    def test_every_runtime_decides_the_boundary_alike(self, runtime: Runtime) -> None:
        # Totals at successive float steps around 0.1 + 0.2. The verdicts
        # follow ir.Near's steps in plain floats, independently of Quollara.
        a, b = 0.1, 0.2
        totals = [a + b]
        for _ in range(6):
            totals = [math.nextafter(totals[0], -math.inf), *totals]
            totals = [*totals, math.nextafter(totals[-1], math.inf)]

        def near(total: float) -> bool:
            sizes = (abs(a) + abs(b)) + abs(total)
            return abs((a + b) - total) <= 0.0 + sizes * (3 * 2.0**-53)

        expected: list[bool | None] = [near(total) for total in totals]
        # The boundary is inside the totals.
        assert False in expected
        assert True in expected
        table = pa.table(
            {"a": [a] * len(totals), "b": [b] * len(totals), "total": totals}
        )
        assert_predicate(
            runtime, table, (ir.col("a") + ir.col("b")).near(ir.col("total")), expected
        )

    def test_tolerance_applies_to_computed_float_values(self, runtime: Runtime) -> None:
        table = pa.table(
            {"a": [0.1, 0.1, None], "b": [0.2, 0.3, 0.2], "total": [0.3, 0.3, 0.3]}
        )
        assert_predicate(
            runtime,
            table,
            (ir.col("a") + ir.col("b")).near(ir.col("total"), within=1e-9),
            [True, False, None],
        )

    def test_float32_values_and_float64_literal_are_not_narrowed(
        self, runtime: Runtime
    ) -> None:
        # A Float32 2**24 stands for every value its rounding reaches, up to
        # about 4 away. 2**24 + 5 narrowed to Float32 would be 2**24 + 4,
        # within that; kept exact, it is 5 away, beyond it.
        if (
            isinstance(runtime, NativeRuntime)
            and runtime.stores(pa.float32()) != pa.float32()
        ):
            pytest.skip(f"{runtime.name} holds Float32 values as Float64")
        table = pa.table({"x": pa.array([2**24, None], pa.float32())})
        assert_predicate(runtime, table, ir.col("x").near(2**24 + 1), [True, None])
        assert_predicate(runtime, table, ir.col("x").near(2**24 + 5), [False, None])
        assert_predicate(
            runtime, table, ir.col("x").near(2**24 + 5, within=1), [True, None]
        )

    def test_subtraction_overflow_is_outside_every_finite_tolerance(
        self, runtime: Runtime
    ) -> None:
        table = pa.table({"left": [1e308], "right": [-1e308]})
        assert_predicate(
            runtime,
            table,
            ir.col("left").near(ir.col("right"), within=1e308),
            [False],
        )


class TestRegexMatch:
    @pytest.mark.parametrize(
        ("pattern", "value"),
        [
            ("[ a]", " "),
            ("[#a]", "#"),
            ("a b", "a b"),
            ("a#b", "a#b"),
            ("a\u00a0b", "a\u00a0b"),
        ],
    )
    def test_whitespace_and_hash_match_themselves(
        self, runtime: Runtime, pattern: str, value: str
    ) -> None:
        expression = ir.col("text").matches(pattern)
        assert_predicate(runtime, pa.table({"text": [value]}), expression, [True])

    @pytest.mark.parametrize(
        ("pattern", "values", "expected"),
        [
            (
                "^.$",
                ["\n", "\r", "\u2028", "\x1f", None],
                [False, True, True, True, None],
            ),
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
        self,
        runtime: Runtime,
        pattern: str,
        values: list[str | None],
        expected: list[bool | None],
    ) -> None:
        assert_predicate(
            runtime, pa.table({"x": values}), ir.col("x").matches(pattern), expected
        )

    @pytest.mark.parametrize("pattern", PATTERNS)
    @given(values=st.lists(st.none() | COLUMNS["str"][1], max_size=6))
    def test_every_generated_pattern_reaches_the_runtime(
        self, runtime: Runtime, pattern: str, values: list[str | None]
    ) -> None:
        table = pa.table({"x": pa.array(values, pa.string())})
        predicate = ir.col("x").matches(pattern)
        rows = table.to_pylist()
        expected = [evaluate(predicate, rows, i) for i in range(len(rows))]
        event(f"pattern {pattern!r}")
        assert_predicate(runtime, table, predicate, expected)


class TestIsValidDate:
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
        self, runtime: Runtime, dtype: pa.DataType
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
                {
                    "valid": ir.count_where(expr),
                    "missing": ir.count_where(expr.is_null()),
                },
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
        self, runtime: Runtime, value: Any
    ) -> None:
        table = pa.table({"date": [value.isoformat()]})
        result = compute(
            runtime,
            table,
            Plan({"valid": ir.count_where(ir.col("date").is_valid_date())}),
        )
        assert result.errors == {}
        assert result.values == {"valid": 1}

    @pytest.mark.parametrize(
        ("format", "values"),
        [
            (
                "%d/%m/%Y",
                {
                    "29/02/2024": True,
                    "01/09/2026": True,
                    "29/02/2023": False,
                    "31/09/2026": False,
                    "01/13/2026": False,
                    "1/09/2026": False,
                    " 01/09/2026": False,
                    "01/09/0000": False,
                    "01-09-2026": False,
                },
            ),
            (
                "%Y-%m-%dT%H:%M:%S",
                {
                    "2026-12-31T23:59:59": True,
                    "2026-12-31T24:00:00": False,
                    "2026-12-31T23:60:00": False,
                    "2026-12-31T23:59:60": False,
                    "2026-02-30T00:00:00": False,
                    "2026-12-31 23:59:59": False,
                },
            ),
            (
                "%Y%m%d",
                {
                    "20240229": True,
                    "20230229": False,
                    "2024022": False,
                    "202402291": False,
                },
            ),
            (
                "%Y-%m",
                {"2026-12": True, "2026-00": False, "2026-13": False, "0000-01": False},
            ),
            (
                # A literal dot is a dot, not any character.
                "%d.%m.%Y %H:%M",
                {"31.12.2026 23:59": True, "31x12x2026 23:59": False},
            ),
            (
                # _ and % mean something to LIKE; here they are characters.
                "%Y_%m_%d %%",
                {"2026_01_31 %": True, "2026a01a31 %": False, "2026_01_31 x": False},
            ),
        ],
        ids=["dd/mm/yyyy", "timestamp", "compact", "month", "dots", "like-characters"],
    )
    def test_a_format_checks_shape_ranges_and_calendar(
        self, runtime: Runtime, format: str, values: dict[str, bool]
    ) -> None:
        table = pa.table({"date": pa.array([*values, None], pa.string())})
        expression = ir.col("date").is_valid_date(format=format)
        assert_expression(runtime, table, expression, [*values.values(), None])

    @given(
        value=st.datetimes(min_value=datetime(1, 1, 1)),
        format=st.sampled_from(
            ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y%m%d", "%Y-%m-%dT%H:%M:%S"]
        ),
    )
    def test_every_date_written_in_a_format_is_valid(
        self, runtime: Runtime, value: datetime, format: str
    ) -> None:
        # Written by hand: strftime does not pad years below 1000 everywhere.
        parts = {
            "%Y": f"{value.year:04d}",
            "%m": f"{value.month:02d}",
            "%d": f"{value.day:02d}",
            "%H": f"{value.hour:02d}",
            "%M": f"{value.minute:02d}",
            "%S": f"{value.second:02d}",
        }
        text = format
        for directive, part in parts.items():
            text = text.replace(directive, part)
        table = pa.table({"date": [text]})
        result = compute(
            runtime,
            table,
            Plan(
                {"valid": ir.count_where(ir.col("date").is_valid_date(format=format))}
            ),
        )
        assert result.errors == {}
        assert result.values == {"valid": 1}


class TestAdd:
    def test_float32_addition_and_comparison_keep_the_exact_widened_value(
        self,
        runtime: Runtime,
    ) -> None:
        table = pa.table({"x": pa.array([2**24, None], pa.float32())})
        assert_predicate(
            runtime, table, (ir.col("x") + 1.0).eq(2**24 + 1), [True, None]
        )

    @pytest.mark.parametrize("dtype", [pa.int8(), pa.int16(), pa.int32(), pa.int64()])
    def test_integer_addition_widens_before_computation(
        self, runtime: Runtime, dtype: pa.DataType
    ) -> None:
        table = pa.table(
            {
                "a": pa.array([127, -128, 0, None], dtype),
                "b": pa.array([127, -128, 1, 1], dtype),
            }
        )
        assert_expression(
            runtime, table, ir.col("a") + ir.col("b"), [254, -256, 1, None]
        )

    def test_integer_addition_is_exact_above_float_precision(
        self, runtime: Runtime
    ) -> None:
        table = pa.table({"a": [2**53, 2**63 - 2, -(2**63), None], "b": [1, 1, 0, 1]})
        assert_expression(
            runtime,
            table,
            ir.col("a") + ir.col("b"),
            [2**53 + 1, 2**63 - 1, -(2**63), None],
        )

    def test_decimal_addition_is_exact_and_widens_before_computation(
        self,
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
                "b": pa.array(
                    [Decimal("0.01"), Decimal("0.20"), Decimal("1.00")], dtype
                ),
            }
        )
        assert_expression(
            runtime,
            table,
            ir.col("a") + ir.col("b"),
            [
                Decimal("100000000000000000000000000000000000.00"),
                Decimal("81.30"),
                None,
            ],
        )

    def test_decimal_literals_and_nested_additions(self, runtime: Runtime) -> None:
        table = pa.table({"a": pa.array([Decimal("99.99"), None], pa.decimal128(4, 2))})
        assert_expression(
            runtime,
            table,
            (ir.col("a") + Decimal("0.01")) + Decimal("1.00"),
            [Decimal("101.00"), None],
        )

    def test_float_addition_uses_double_precision_and_ieee_special_values(
        self,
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
            {
                "a": [math.nan, math.inf, math.inf, 1e308],
                "b": [1.0, 1.0, -math.inf, 1e308],
            }
        )
        assert_expression(
            runtime,
            special,
            ir.col("a") + ir.col("b"),
            [math.nan, math.inf, math.nan, math.inf],
        )

    @pytest.mark.parametrize(
        "dtype", [pa.null(), pa.int64(), pa.float64(), pa.decimal128(10, 2)]
    )
    def test_null_only_and_empty_additions(
        self, runtime: Runtime, dtype: pa.DataType
    ) -> None:
        for rows in [0, 2]:
            table = pa.table(
                {
                    "a": pa.array([None] * rows, dtype),
                    "b": pa.array([None] * rows, dtype),
                }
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

    @pytest.mark.parametrize(("value", "step"), [(2**63 - 1, 1), (-(2**63), -1)])
    def test_integer_overflow_and_underflow_never_wrap(
        self, runtime: Runtime, value: int, step: int
    ) -> None:
        table = pa.table({"a": [value]})
        expr = (ir.col("a") + step) + (-step)
        result = compute(runtime, table, Plan({"value": ir.minimum(expr)}))
        assert not result.values
        assert typed(result.errors) == {
            "value": (ErrorType.INVALID_DATA, "add result does not fit signed Int64")
        }

    def test_constant_addition_does_not_execute_on_empty_input(
        self, runtime: Runtime
    ) -> None:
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
        self,
        runtime: Runtime,
    ) -> None:
        table = pa.table({"id": [1]})
        result = compute(
            runtime, table, Plan({"value": ir.minimum(ir.lit(2**63 - 1) + 1)})
        )
        assert typed(result.errors) == {
            "value": (ErrorType.INVALID_DATA, "add result does not fit signed Int64")
        }


_CONVERT = "an integer is too large to convert to a float exactly"


def assert_fails(runtime: Runtime, table: pa.Table, expr: ir.Expr, cause: str) -> None:
    """Checks that the expression fails on the table's rows, with these words."""
    rows = table.to_pylist()

    def evaluate_all() -> None:
        for i in range(len(rows)):
            evaluate(expr, rows, i)

    with pytest.raises(ArithmeticError):
        evaluate_all()
    result = compute(runtime, table, Plan({"value": ir.minimum(expr)}))
    assert not result.values
    assert typed(result.errors) == {"value": (ErrorType.INVALID_DATA, cause)}


class TestSub:
    def test_integer_subtraction_is_exact_above_float_precision(
        self, runtime: Runtime
    ) -> None:
        table = pa.table({"a": [2**53 + 1, -(2**63) + 1, 5, None], "b": [1, 1, 7, 1]})
        assert_expression(
            runtime,
            table,
            ir.col("a") - ir.col("b"),
            [2**53, -(2**63), -2, None],
        )

    def test_integer_underflow_never_wraps(self, runtime: Runtime) -> None:
        table = pa.table({"a": [-(2**63)], "b": [1]})
        assert_fails(
            runtime,
            table,
            ir.col("a") - ir.col("b"),
            "sub result does not fit signed Int64",
        )

    def test_decimal_subtraction_is_exact(self, runtime: Runtime) -> None:
        dtype = pa.decimal128(10, 2)
        table = pa.table(
            {
                "a": pa.array([Decimal("0.30"), Decimal("-5.00"), None], dtype),
                "b": pa.array(
                    [Decimal("0.10"), Decimal("99999999.99"), Decimal("1")], dtype
                ),
            }
        )
        assert_expression(
            runtime,
            table,
            ir.col("a") - ir.col("b"),
            [Decimal("0.20"), Decimal("-100000004.99"), None],
        )

    def test_an_integer_with_a_float_subtracts_in_float64(
        self, runtime: Runtime
    ) -> None:
        table = pa.table({"a": [3, 2**53, None], "b": [0.5, 1.0, 1.0]})
        assert_expression(
            runtime, table, ir.col("a") - ir.col("b"), [2.5, 2.0**53 - 1, None]
        )


class TestMul:
    def test_integer_products_are_exact_above_float_precision(
        self, runtime: Runtime
    ) -> None:
        table = pa.table(
            {"a": [2**31, -(2**31), 3, None], "b": [2**31 - 1, 2**32, -7, 2]}
        )
        assert_expression(
            runtime,
            table,
            ir.col("a") * ir.col("b"),
            [2**31 * (2**31 - 1), -(2**63), -21, None],
        )

    @pytest.mark.parametrize(("a", "b"), [(2**62, 2), (-(2**62), 3), (-(2**63), -1)])
    def test_integer_overflow_never_wraps(
        self, runtime: Runtime, a: int, b: int
    ) -> None:
        table = pa.table({"a": [a], "b": [b]})
        assert_fails(
            runtime,
            table,
            ir.col("a") * ir.col("b"),
            "mul result does not fit signed Int64",
        )

    def test_decimal_products_keep_every_digit(self, runtime: Runtime) -> None:
        table = pa.table(
            {
                "a": pa.array(
                    [Decimal("1.25"), Decimal("123456789012345678.12"), None],
                    pa.decimal128(20, 2),
                ),
                "b": pa.array(
                    [Decimal("2.5"), Decimal("1234567890123456.7"), Decimal("1")],
                    pa.decimal128(17, 1),
                ),
            }
        )
        assert_expression(
            runtime,
            table,
            ir.col("a") * ir.col("b"),
            [
                Decimal("3.125"),
                Decimal("152415787532388355551288023479957.404"),
                None,
            ],
        )

    def test_an_integer_with_a_decimal_is_read_exactly(self, runtime: Runtime) -> None:
        table = pa.table(
            {
                "q": pa.array([3, -2, None], pa.int64()),
                "p": pa.array(
                    [Decimal("1.10"), Decimal("0.05"), Decimal("1")],
                    pa.decimal128(5, 2),
                ),
            }
        )
        assert_expression(
            runtime,
            table,
            ir.col("q") * ir.col("p"),
            [Decimal("3.30"), Decimal("-0.10"), None],
        )

    def test_an_integer_with_a_float_converts_exactly(self, runtime: Runtime) -> None:
        table = pa.table({"q": [3, 2**53, -(2**53), None], "p": [1.1, 0.5, 1.0, 2.0]})
        assert_expression(
            runtime,
            table,
            ir.col("q") * ir.col("p"),
            [3 * 1.1, 2.0**52, -(2.0**53), None],
        )

    @pytest.mark.parametrize("q", [2**53 + 1, -(2**53) - 1, 2**62])
    def test_an_integer_too_large_for_a_float_fails_the_row(
        self, runtime: Runtime, q: int
    ) -> None:
        table = pa.table({"q": [q], "p": [1.0]})
        assert_fails(runtime, table, ir.col("q") * ir.col("p"), _CONVERT)

    def test_float_products_follow_ieee_754(self, runtime: Runtime) -> None:
        table = pa.table(
            {
                "a": pa.array([math.inf, math.nan, 1e308, 2**24, -0.0], pa.float64()),
                "b": pa.array([0.0, 1.0, 10.0, 2**24 + 1, 5.0], pa.float64()),
            }
        )
        assert_expression(
            runtime,
            table,
            ir.col("a") * ir.col("b"),
            [math.nan, math.nan, math.inf, float(2**24 * (2**24 + 1)), -0.0],
        )

    def test_market_value_is_quantity_times_price_to_the_cent(
        self, runtime: Runtime
    ) -> None:
        table = pa.table(
            {
                "q": pa.array([3, 1000000, 7, None, 4], pa.int64()),
                "p": pa.array([1.1, 0.07, 19.99, 1.0, math.nan], pa.float64()),
                "mv": pa.array([3.3, 70000.0, 139.94, 1.0, math.nan], pa.float64()),
            }
        )
        condition = (ir.col("q") * ir.col("p")).near(ir.col("mv"), within=0.005)
        assert_predicate(runtime, table, condition, [True, True, False, None, True])


class TestDiv:
    def test_integers_divide_as_float64(self, runtime: Runtime) -> None:
        table = pa.table({"a": [7, 1, -9, None], "b": [2, 3, 4, 1]})
        assert_expression(
            runtime, table, ir.col("a") / ir.col("b"), [3.5, 1 / 3, -2.25, None]
        )

    @pytest.mark.parametrize(
        ("dtype", "zero"), [(pa.int64(), 0), (pa.float64(), 0.0), (pa.float64(), -0.0)]
    )
    def test_a_zero_divisor_fails_the_row(
        self, runtime: Runtime, dtype: pa.DataType, zero: object
    ) -> None:
        table = pa.table({"a": pa.array([1], dtype), "b": pa.array([zero], dtype)})
        # Integers convert to floats too; a runtime names every cause it can have.
        cause = "a divisor is zero" + (f" or {_CONVERT}" if dtype == pa.int64() else "")
        assert_fails(runtime, table, ir.col("a") / ir.col("b"), cause)

    def test_a_missing_divisor_is_missing_not_failed(self, runtime: Runtime) -> None:
        table = pa.table(
            {
                "a": pa.array([0.0, None], pa.float64()),
                "b": pa.array([None, 0.0], pa.float64()),
            }
        )
        assert_expression(runtime, table, ir.col("a") / ir.col("b"), [None, None])

    def test_float_quotients_follow_ieee_754(self, runtime: Runtime) -> None:
        table = pa.table(
            {
                "a": pa.array([math.inf, math.nan, 1e308, 1.0], pa.float64()),
                "b": pa.array([math.inf, 2.0, 1e-10, 3.0], pa.float64()),
            }
        )
        assert_expression(
            runtime,
            table,
            ir.col("a") / ir.col("b"),
            [math.nan, math.nan, math.inf, 1 / 3],
        )

    def test_a_quotient_is_near_its_value_up_to_float_rounding(
        self, runtime: Runtime
    ) -> None:
        table = pa.table(
            {
                "filled": [0.3, 1.0, 2.0],
                "ordered": [0.1, 3.0, 4.0],
                "share": [3.0, 0.3333333333333333, 0.6],
            }
        )
        condition = (ir.col("filled") / ir.col("ordered")).near(ir.col("share"))
        assert_predicate(runtime, table, condition, [True, True, False])


class TestNeg:
    def test_negates_every_number_family(self, runtime: Runtime) -> None:
        table = pa.table(
            {
                "i": pa.array([2**63 - 1, 0, None], pa.int64()),
                "f": pa.array([0.0, math.inf, math.nan], pa.float64()),
                "d": pa.array(
                    [Decimal("1.50"), Decimal("-0.01"), None], pa.decimal128(5, 2)
                ),
            }
        )
        assert_expression(runtime, table, -ir.col("i"), [-(2**63) + 1, 0, None])
        assert_expression(runtime, table, -ir.col("f"), [-0.0, -math.inf, math.nan])
        assert_expression(
            runtime, table, -ir.col("d"), [Decimal("-1.50"), Decimal("0.01"), None]
        )

    def test_the_smallest_integer_has_no_negation(self, runtime: Runtime) -> None:
        table = pa.table({"i": [-(2**63)]})
        assert_fails(
            runtime, table, -ir.col("i"), "neg result does not fit signed Int64"
        )


class TestAbs:
    def test_absolute_values_of_every_number_family(self, runtime: Runtime) -> None:
        table = pa.table(
            {
                "i": pa.array([-(2**63) + 1, 7, None], pa.int64()),
                "f": pa.array([-0.0, -math.inf, math.nan], pa.float64()),
                "d": pa.array(
                    [Decimal("-1.50"), Decimal("0.01"), None], pa.decimal128(5, 2)
                ),
            }
        )
        assert_expression(runtime, table, abs(ir.col("i")), [2**63 - 1, 7, None])
        assert_expression(runtime, table, abs(ir.col("f")), [0.0, math.inf, math.nan])
        assert_expression(
            runtime, table, abs(ir.col("d")), [Decimal("1.50"), Decimal("0.01"), None]
        )

    def test_the_smallest_integer_has_no_absolute_value(self, runtime: Runtime) -> None:
        table = pa.table({"i": [-(2**63)]})
        assert_fails(
            runtime, table, abs(ir.col("i")), "abs result does not fit signed Int64"
        )

    def test_a_distance_within_a_bound(self, runtime: Runtime) -> None:
        table = pa.table({"end": [10, 3, None], "start": [4, 9, 1]})
        condition = abs(ir.col("end") - ir.col("start")).le(5)
        assert_predicate(runtime, table, condition, [False, False, None])


class TestCountTrue:
    def test_counts_fifty_categories_and_ignores_nulls(self, runtime: Runtime) -> None:
        table = pa.table({f"c{i}": [True, i % 2 == 0, None, False] for i in range(50)})
        expr = ir.count_true(*(ir.col(c) for c in table.column_names))
        assert_expression(runtime, table, expr, [50, 25, 0, 0])


class TestConstantExpressions:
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
        self, runtime: Runtime, rows: int, expr: ir.Expr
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
            name: aggregate(metric, table.to_pylist())
            for name, metric in metrics.items()
        }
        assert result.failing_rows is not None
        assert result.failing_rows.indices["all"].to_pylist() == list(range(rows))

    @pytest.mark.parametrize("applies_to", [0, 1, 2])
    def test_use_the_scoped_row_count(self, runtime: Runtime, applies_to: int) -> None:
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
        assert result.failing_rows.rows.column("id").to_pylist() == list(
            range(applies_to)
        )
