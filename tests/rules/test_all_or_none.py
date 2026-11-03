import pytest

from quollara.core import ir
from quollara.rules import AllOrNone


class TestAllOrNone:
    def test_a_row_fails_with_some_of_the_columns_but_not_all(self) -> None:
        rule = AllOrNone(["start", "end", "days"])
        present = ir.count_true(
            ir.col("start").is_not_null(),
            ir.col("end").is_not_null(),
            ir.col("days").is_not_null(),
        )

        assert rule.failing_rows() == present.between(1, 2)

    def test_it_judges_missing_values_so_skips_no_row(self) -> None:
        outcome = AllOrNone(["start", "end"]).evaluate({"rows": 10, "failing": 2})

        assert (outcome.passed, outcome.failing, outcome.skipped) == (False, 2, 0)
        assert outcome.message == "2 of 10 rows have some of the columns, not all"

    @pytest.mark.parametrize(
        ("columns", "description"),
        [
            (["start", "end"], "start and end are all present or all missing"),
            (["a", "b", "c"], "a, b and c are all present or all missing"),
        ],
    )
    def test_describe_names_the_columns(
        self, columns: list[str], description: str
    ) -> None:
        assert AllOrNone(columns).describe() == description

    def test_one_column_is_refused(self) -> None:
        with pytest.raises(ValueError, match="at least two columns"):
            AllOrNone(["start"])
