import pytest

from quollara.core import ir
from quollara.core.rule import Outcome, Requirement, Unit
from quollara.rules import ColumnsAscending

A, B, C = ir.col("a"), ir.col("b"), ir.col("c")
DECIDED = ir.count_true(A.is_not_null(), B.is_not_null(), C.is_not_null()).ge(2)


class TestColumnsAscending:
    def test_every_pair_is_compared_not_only_neighbours(self) -> None:
        rule = ColumnsAscending(["a", "b", "c"])

        assert rule.failing_rows() == A.gt(B) | A.gt(C) | B.gt(C)

    def test_strict_also_fails_equal_values(self) -> None:
        assert ColumnsAscending(["a", "b"], strict=True).failing_rows() == A.ge(B)

    def test_metrics_count_rows_with_two_values_and_the_columns_missing(self) -> None:
        rule = ColumnsAscending(["a", "b", "c"])

        assert rule.metrics() == {
            "rows": ir.row_count(),
            "decided": ir.count_where(DECIDED),
            "failing": ir.count_where(rule.failing_rows()),
            "invalid": ir.count_invalid(),
            "missing_0": ir.count_where(~DECIDED & A.is_null()),
            "missing_1": ir.count_where(~DECIDED & B.is_null()),
            "missing_2": ir.count_where(~DECIDED & C.is_null()),
        }

    def test_rows_with_fewer_than_two_values_are_skipped(self) -> None:
        outcome = ColumnsAscending(["a", "b", "c"]).evaluate(
            {
                "rows": 10,
                "decided": 8,
                "failing": 2,
                "missing_0": 0,
                "missing_1": 2,
                "missing_2": 1,
            }
        )

        assert outcome == Outcome(
            passed=False,
            observed=0.75,
            unit=Unit.SHARE,
            required=Requirement(minimum=1.0),
            failing=2,
            skipped=2,
            missing_columns=("b", "c"),
            message="2 of 8 rows are out of order",
        )

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (ColumnsAscending(["a", "b"]), "a ≤ b, where both are present"),
            (
                ColumnsAscending(["a", "b"], strict=True),
                "a < b, where both are present",
            ),
            (ColumnsAscending(["a", "b", "c"]), "a ≤ b ≤ c, for the values present"),
            (
                ColumnsAscending(["a", "b"], mostly=0.9),
                "a ≤ b, where both are present in at least 90% of rows",
            ),
        ],
    )
    def test_describe_states_the_order(
        self, rule: ColumnsAscending, description: str
    ) -> None:
        assert (
            rule.describe()
            == f"{description}. Rows with fewer than two present values are skipped."
        )

    @pytest.mark.parametrize(
        ("columns", "error", "message"),
        [
            (["a"], ValueError, "at least two columns"),
            (["a", "b", "a"], ValueError, "'a' more than once"),
            ("ab", TypeError, "a list of columns, not a string"),
        ],
    )
    def test_invalid_columns_fail_when_created(
        self, columns: object, error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            ColumnsAscending(columns)  # type: ignore[arg-type]

    def test_check_id_names_the_columns_in_order(self) -> None:
        rule = ColumnsAscending(["created", "shipped"])

        assert rule.check_id == "columns_ascending:created,shipped"
