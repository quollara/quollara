import pytest

from quollara.core import ir
from quollara.rules import ColumnsEqual

A, B, C = ir.col("a"), ir.col("b"), ir.col("c")


class TestColumnsEqual:
    def test_every_pair_of_present_values_must_agree(self) -> None:
        assert ColumnsEqual(["a", "b", "c"]).failing_rows() == (
            A.ne(B) | A.ne(C) | B.ne(C)
        )

    def test_rows_with_fewer_than_two_values_are_skipped(self) -> None:
        outcome = ColumnsEqual(["a", "b"]).evaluate(
            {"rows": 6, "decided": 4, "failing": 1, "missing_0": 2, "missing_1": 0}
        )

        assert (outcome.passed, outcome.failing, outcome.skipped) == (False, 1, 2)
        assert outcome.missing_columns == ("a",)
        assert outcome.message == "1 of 4 rows have different values"

    def test_no_row_with_two_values_passes_vacuously(self) -> None:
        outcome = ColumnsEqual(["a", "b"]).evaluate(
            {"rows": 2, "decided": 0, "failing": 0, "missing_0": 2, "missing_1": 1}
        )

        assert outcome.passed
        assert (outcome.skipped, outcome.missing_columns) == (2, ("a", "b"))

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (ColumnsEqual(["a", "b"]), "a = b, where both are present"),
            (ColumnsEqual(["a", "b", "c"]), "a = b = c, for the values present"),
        ],
    )
    def test_describe_states_the_equality(
        self, rule: ColumnsEqual, description: str
    ) -> None:
        assert (
            rule.describe()
            == f"{description}. Rows with fewer than two present values are skipped."
        )

    def test_one_column_is_refused(self) -> None:
        with pytest.raises(ValueError, match="at least two columns"):
            ColumnsEqual(["a"])
