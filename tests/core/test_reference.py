import math
from decimal import Decimal, localcontext
from typing import Any

import pytest
from conformance.means import EXTREME_MEANS
from conformance.values import same
from support.nodes import UnknownAgg, UnknownExpr

from quollara.core import ir
from quollara.core.reference import RowFailure, aggregate, evaluate, rows_where

x = ir.col("x")


class TestEvaluate:
    @pytest.mark.parametrize(
        ("left", "right", "within", "expected"),
        [
            (1.0, 1.0, 0, True),
            (1.0, 1.25, 0.25, True),
            (1.0, 1.25, 0.2, False),
            (1.0, math.nextafter(1.0, 2.0), 0, False),
            (math.nan, math.nan, 0, True),
            (math.nan, 1.0, 1, False),
            (1.0, math.nan, 1, False),
            (math.inf, math.inf, 0, True),
            (-math.inf, -math.inf, 0, True),
            (math.inf, -math.inf, 1, False),
            (math.inf, 1.0, 1, False),
            (None, 1.0, 1, None),
            (1.0, None, 1, None),
            (None, None, 1, None),
            (1e308, -1e308, 1e308, False),
        ],
    )
    def test_near_truth_table(
        self,
        left: float | None,
        right: float | None,
        within: int | float,
        expected: bool | None,
    ) -> None:
        node = ir.col("a").near(ir.col("b"), within=within)

        assert evaluate(node, [{"a": left, "b": right}], 0) is expected

    def test_near_allows_rounding_in_a_float_addition(self) -> None:
        node = (ir.col("a") + ir.col("b")).near(0.3, within=1e-9)

        assert evaluate(node, [{"a": 0.1, "b": 0.2}], 0) is True

    def test_decimal_addition_ignores_the_callers_rounding_context(
        self,
    ) -> None:
        with localcontext() as context:
            context.prec = 2
            actual = evaluate(
                ir.col("a") + ir.col("b"),
                [
                    {
                        "a": Decimal("99999999999999999999999999999999999.99"),
                        "b": Decimal("0.01"),
                    }
                ],
                0,
            )
        assert actual == Decimal("100000000000000000000000000000000000.00")

    def test_integer_overflow_is_visible(self) -> None:
        with pytest.raises(RowFailure, match="signed Int64"):
            evaluate(ir.col("a") + 1, [{"a": 2**63 - 1}], 0)

    @pytest.mark.parametrize(
        ("expr", "row", "expected"),
        [
            (ir.col("a") - ir.col("b"), {"a": 2**53 + 1, "b": 1}, 2**53),
            (ir.col("a") * ir.col("b"), {"a": 3, "b": 0.5}, 1.5),
            (
                ir.col("a") * ir.col("b"),
                {"a": Decimal("1.25"), "b": Decimal("0.5")},
                Decimal("0.625"),
            ),
            (
                ir.col("a") * ir.col("b"),
                {"a": 3, "b": Decimal("0.25")},
                Decimal("0.75"),
            ),
            (ir.col("a") / ir.col("b"), {"a": 1, "b": 4}, 0.25),
            (-ir.col("a"), {"a": Decimal("-1.50")}, Decimal("1.50")),
            (abs(ir.col("a")), {"a": -(2**63) + 1}, 2**63 - 1),
            (ir.col("a") / ir.col("b"), {"a": 1, "b": None}, None),
            (ir.col("a") / ir.col("b"), {"a": None, "b": 0}, None),
        ],
        ids=[
            "integer difference exact",
            "integer times float",
            "decimal product exact",
            "integer times decimal",
            "integers divide as floats",
            "decimal negation",
            "absolute value of an integer",
            "missing divisor",
            "missing dividend before a zero divisor",
        ],
    )
    def test_arithmetic_examples(
        self, expr: ir.Expr, row: dict[str, object], expected: object
    ) -> None:
        actual = evaluate(expr, [row], 0)

        assert actual == expected
        assert type(actual) is type(expected)

    @pytest.mark.parametrize(
        ("expr", "row", "message"),
        [
            (
                ir.col("a") * ir.col("b"),
                {"a": 2**32, "b": 2**31},
                "mul result does not fit signed Int64",
            ),
            (
                ir.col("a") - ir.col("b"),
                {"a": -(2**63), "b": 1},
                "sub result does not fit signed Int64",
            ),
            (-ir.col("a"), {"a": -(2**63)}, "neg result does not fit signed Int64"),
            (abs(ir.col("a")), {"a": -(2**63)}, "abs result does not fit signed Int64"),
            (ir.col("a") / ir.col("b"), {"a": 1.0, "b": 0.0}, "div by zero"),
            (ir.col("a") / ir.col("b"), {"a": 1.0, "b": -0.0}, "div by zero"),
            (
                ir.col("a") * ir.col("b"),
                {"a": 2**53 + 1, "b": 1.0},
                "cannot convert 9007199254740993 to a float exactly",
            ),
        ],
        ids=[
            "product overflow",
            "difference underflow",
            "negation of the smallest integer",
            "absolute value of the smallest integer",
            "zero divisor",
            "negative zero divisor",
            "integer too large for a float",
        ],
    )
    def test_arithmetic_fails_the_row_rather_than_give_a_wrong_value(
        self, expr: ir.Expr, row: dict[str, object], message: str
    ) -> None:
        with pytest.raises(RowFailure, match=message):
            evaluate(expr, [row], 0)

    @pytest.mark.parametrize(
        ("expr", "value", "expected"),
        [
            pytest.param(x.matches("A$"), "A\n", False, id="dollar_is_end_of_string"),
            pytest.param(x.matches("A$"), "A", True, id="dollar_matches_at_end"),
            pytest.param(x.matches("B"), "ABC", True, id="matches_anywhere"),
            pytest.param(x.matches("^[Aa]"), "A", True, id="explicit_letter_cases"),
            pytest.param(x.str_len(), "é", 1, id="length_in_code_points"),
            pytest.param(x.gt(1e300), math.nan, True, id="nan_is_largest"),
            pytest.param(x.eq(ir.col("x")), math.nan, True, id="nan_equals_nan"),
            pytest.param(x.eq(0.0), -0.0, True, id="negative_zero_equals_zero"),
            pytest.param(x.is_in([1, 2]), None, None, id="is_in_null_is_null"),
            pytest.param(x.is_in([]), 1, False, id="is_in_empty_is_false"),
            pytest.param(x.between(1, 3), 3, True, id="between_is_inclusive"),
            pytest.param(x.between(1, 3), None, None, id="between_null_is_null"),
            pytest.param(x.lt("b"), "B", True, id="strings_in_code_point_order"),
        ],
    )
    def test_specification_examples(
        self, expr: ir.Expr, value: Any, expected: Any
    ) -> None:
        assert evaluate(expr, [{"x": value}], 0) == expected

    def test_null_keys_are_never_duplicates(self) -> None:
        rows = [{"x": v} for v in ["A", "A", None, None, "B", math.nan, math.nan]]
        duplicated = ir.is_duplicated(x)

        results = [evaluate(duplicated, rows, i) for i in range(len(rows))]

        assert results == [True, True, None, None, False, True, True]

    def test_an_expression_the_ir_does_not_define_has_no_value(self) -> None:
        with pytest.raises(
            NotImplementedError, match=r"^no reference semantics for UnknownExpr$"
        ):
            evaluate(UnknownExpr(), [{"x": 1}], 0)


class TestAggregate:
    @pytest.mark.parametrize(
        ("values", "expected"),
        [
            ([2**53 + 1, 2**53 + 2], 9007199254740994.0),
            (
                [
                    Decimal("9007199254740993.0000000000"),
                    Decimal("9007199254740994.0000000000"),
                ],
                9007199254740994.0,
            ),
            ([1.0, 1e16, 1e16, -1e16, -1e16], 0.2),
            ([1.0, 1e308, 1e308, -1e308, -1e308], 0.2),
            ([1.0, 1.0, 1e-16], 0.6666666666666667),
        ],
        ids=[
            "integers",
            "decimals",
            "cancellation",
            "overflow-cancellation",
            "round-once",
        ],
    )
    def test_mean_rounds_the_exact_stored_values_once(
        self, values: list[int | float | Decimal], expected: float
    ) -> None:
        with localcontext() as context:
            context.prec = 2
            actual = aggregate(ir.mean(x), [{"x": value} for value in values])

        assert actual == expected

    @pytest.mark.parametrize(
        ("agg", "values", "expected"),
        [
            pytest.param(
                ir.maximum(x), [1.0, math.nan, 3.0], math.nan, id="max_nan_wins"
            ),
            pytest.param(ir.minimum(x), [1.0, math.nan, 3.0], 1.0, id="min_skips_nan"),
            pytest.param(ir.minimum(x), [math.nan], math.nan, id="min_of_only_nan"),
            pytest.param(ir.maximum(x), [None, None], None, id="max_of_nulls"),
            pytest.param(ir.n_unique(x), ["A", "A", None], 1, id="n_unique_skips_null"),
            pytest.param(
                ir.n_unique(x), [math.nan, math.nan], 1, id="n_unique_one_nan"
            ),
            pytest.param(ir.mean(x), [1, 2], 1.5, id="mean_of_integers"),
            pytest.param(ir.mean(x), [None], None, id="mean_of_nulls"),
        ],
    )
    def test_aggregation_examples(
        self, agg: ir.Agg, values: list[Any], expected: Any
    ) -> None:
        assert same(aggregate(agg, [{"x": value} for value in values]), expected)

    def test_an_aggregation_the_ir_does_not_define_has_no_value(self) -> None:
        with pytest.raises(
            NotImplementedError, match=r"^no reference semantics for UnknownAgg$"
        ):
            aggregate(UnknownAgg(), [{"x": 1}])

    @pytest.mark.parametrize(("values", "expected"), EXTREME_MEANS)
    def test_mean_of_extreme_values(
        self, values: list[float | None], expected: float
    ) -> None:
        rows = [{"x": value} for value in values]

        assert same(aggregate(ir.mean(x), rows), expected)


class TestRowsWhere:
    def test_a_row_the_condition_fails_on_is_left_out(self) -> None:
        rows = [{"x": 2**63 - 1}, {"x": 1}]

        assert rows_where(ir.col("x").add(1).gt(0), rows) == [1]

    def test_a_filter_keeps_the_rows_where_its_condition_is_true(self) -> None:
        rows = [{"x": v} for v in [1, None, 3, 0]]

        assert rows_where(x.gt(0), rows) == [0, 2]  # null and false leave a row out


BIG = 2**63 - 1


class TestFails:
    @pytest.mark.parametrize(
        ("row", "expected"),
        [
            ({"a": BIG, "b": 1}, True),
            ({"a": 1, "b": 1}, False),
            ({"a": None, "b": 1}, False),
        ],
        ids=["overflow", "fits", "missing"],
    )
    def test_says_where_a_sum_does_not_fit_and_is_never_missing(
        self, row: dict[str, int | None], expected: bool
    ) -> None:
        assert evaluate(ir.fails(ir.col("a").add(ir.col("b"))), [row], 0) is expected

    def test_a_failure_passes_through_or_whatever_the_other_side(self) -> None:
        either = ir.col("a").add(1).gt(0) | ir.lit(True)

        with pytest.raises(RowFailure):
            evaluate(either, [{"a": BIG}], 0)
        assert evaluate(ir.fails(either), [{"a": BIG}], 0) is True

    def test_a_row_whose_key_fails_is_the_duplicate_of_none(self) -> None:
        rows = [{"a": BIG}, {"a": 0}, {"a": 0}]
        duplicated = ir.is_duplicated(ir.col("a").add(1))

        assert [evaluate(duplicated, rows, i) for i in (1, 2)] == [True, True]
        with pytest.raises(RowFailure):
            evaluate(duplicated, rows, 0)
