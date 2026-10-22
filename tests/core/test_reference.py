import math
from decimal import Decimal, localcontext
from typing import Any

import pytest
from conformance.means import EXTREME_MEANS
from conformance.values import same
from support.nodes import UnknownAgg, UnknownExpr

from quollara.core import ir
from quollara.core.reference import aggregate, evaluate, rows_where

x = ir.col("x")


class TestEvaluate:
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
        with pytest.raises(OverflowError, match="signed Int64"):
            evaluate(ir.col("a") + 1, [{"a": 2**63 - 1}], 0)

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
    def test_a_filter_keeps_the_rows_where_its_condition_is_true(self) -> None:
        rows = [{"x": v} for v in [1, None, 3, 0]]

        assert rows_where(x.gt(0), rows) == [0, 2]  # null and false leave a row out
