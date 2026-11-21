from decimal import Decimal

import pytest

from quollara.core import ir
from quollara.rules import SumEquals

A, B, TOTAL = ir.col("a"), ir.col("b"), ir.col("total")


class TestSumEquals:
    @pytest.mark.parametrize(
        ("rule", "condition"),
        [
            # near compares integers and decimals exactly, floats up to rounding.
            (SumEquals(["a", "b"], "total"), (A + B).near(TOTAL)),
            (SumEquals(["a", "b"], 100), (A + B).near(100)),
            (SumEquals(["a", "b"], Decimal("1.50")), (A + B).near(Decimal("1.50"))),
            (
                SumEquals(["a", "b"], "total", within=0.01),
                (A + B).near(TOTAL, within=0.01),
            ),
        ],
        ids=["column", "number", "decimal", "within"],
    )
    def test_a_row_fails_where_its_sum_differs_from_the_total(
        self, rule: SumEquals, condition: ir.Expr
    ) -> None:
        assert rule.failing_rows() == ~condition

    def test_metrics_say_which_columns_were_missing_in_skipped_rows(self) -> None:
        rule = SumEquals(["a", "b"], "total")
        undecided = (A + B).near(TOTAL).is_null()

        assert rule.metrics() == {
            "rows": ir.row_count(),
            "undecided": ir.count_where(undecided),
            "failing": ir.count_where(rule.failing_rows()),
            "invalid": ir.count_invalid(),
            "missing_0": ir.count_where(undecided & A.is_null()),
            "missing_1": ir.count_where(undecided & B.is_null()),
            "missing_2": ir.count_where(undecided & TOTAL.is_null()),
        }

    def test_rows_missing_a_value_are_skipped(self) -> None:
        outcome = SumEquals(["a", "b"], "total").evaluate(
            {
                "rows": 10,
                "undecided": 2,
                "failing": 1,
                "missing_0": 0,
                "missing_1": 0,
                "missing_2": 2,
            }
        )

        assert (outcome.passed, outcome.failing, outcome.skipped) == (False, 1, 2)
        assert outcome.missing_columns == ("total",)
        assert outcome.message == "1 of 8 rows does not add up"

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (SumEquals(["subtotal", "tax"], "total"), "subtotal + tax = total"),
            (SumEquals(["card", "gift"], 100), "card + gift = 100"),
            (
                SumEquals(["item", "box"], "shipped", within=0.01),
                "item + box = shipped, within 0.01",
            ),
            (
                SumEquals(["a", "b", "c"], Decimal("1.50"), mostly=0.5),
                "a + b + c = 1.50 in at least 50% of rows",
            ),
        ],
    )
    def test_describe_states_the_sum(self, rule: SumEquals, description: str) -> None:
        assert (
            rule.describe()
            == f"{description}. Rows missing any of these values are skipped."
        )

    @pytest.mark.parametrize(
        ("kwargs", "error", "message"),
        [
            ({"columns": ["a"], "total": "t"}, ValueError, "at least two columns"),
            (
                {"columns": ["a", "b"], "total": "a"},
                ValueError,
                "both added and the total",
            ),
            (
                {"columns": ["a", "b"], "total": True},
                TypeError,
                "column name or a number",
            ),
            (
                {"columns": ["a", "b"], "total": None},
                TypeError,
                "column name or a number",
            ),
            (
                {"columns": ["a", "b"], "total": "t", "within": -1},
                ValueError,
                "finite, nonnegative",
            ),
        ],
    )
    def test_invalid_rules_fail_when_created(
        self, kwargs: dict[str, object], error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            SumEquals(**kwargs)  # type: ignore[arg-type]

    def test_check_id_names_the_total_last(self) -> None:
        assert SumEquals(["a", "b"], "total").check_id == "sum_equals:a,b,total"
