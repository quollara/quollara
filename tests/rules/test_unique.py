import pytest

from quollara.core import ir
from quollara.core.rule import Outcome
from quollara.rules import Unique


class TestUnique:
    def test_a_single_column_or_several(self) -> None:
        assert Unique("Licence No.").columns == ("Licence No.",)
        assert Unique(["Category", "Licence No."]).columns == (
            "Category",
            "Licence No.",
        )

    def test_metrics_and_failing_rows(self) -> None:
        a, b = ir.col("a"), ir.col("b")
        rule = Unique(["a", "b"])

        assert rule.failing_rows() == ir.is_duplicated(a, b)
        assert rule.metrics() == {
            "rows": ir.row_count(),
            "keyed": ir.count_where(a.is_not_null() & b.is_not_null()),
            "duplicated": ir.count_where(ir.is_duplicated(a, b)),
            "invalid": ir.count_invalid(),
            "missing_0": ir.count_where(a.is_null()),
            "missing_1": ir.count_where(b.is_null()),
        }

    @pytest.mark.parametrize(
        ("duplicated", "mostly", "passed"),
        [(0, 1.0, True), (2, 1.0, False), (2, 0.98, True), (3, 0.98, False)],
    )
    def test_passes_when_the_unique_share_reaches_mostly(
        self, duplicated: int, mostly: float, passed: bool
    ) -> None:
        outcome = Unique("k", mostly=mostly).evaluate(
            {"rows": 100, "keyed": 100, "duplicated": duplicated}
        )

        assert outcome.passed is passed
        assert outcome.failing == duplicated
        assert outcome.message == f"{duplicated} of 100 rows have a duplicate"

    def test_no_keyed_rows_passes_vacuously(self) -> None:
        outcome = Unique("k").evaluate({"rows": 2, "keyed": 0, "duplicated": 0})

        assert outcome == Outcome.vacuous_pass(
            "no rows to check", skipped=2, missing_columns=["k"]
        )

    def test_rows_with_an_incomplete_key_are_skipped_naming_the_missing_columns(
        self,
    ) -> None:
        outcome = Unique(["a", "b", "c"]).evaluate(
            {
                "rows": 10,
                "keyed": 7,
                "duplicated": 2,
                "missing_0": 0,
                "missing_1": 3,
                "missing_2": 1,
            }
        )

        assert outcome.message == "2 of 7 rows have a duplicate"
        assert (outcome.skipped, outcome.missing_columns) == (3, ("b", "c"))

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (
                Unique("Licence No."),
                "Licence No. is unique. Rows missing Licence No. are skipped.",
            ),
            (
                Unique(["a", "b"]),
                "the combination of a and b is unique. "
                "Rows missing any of these values are skipped.",
            ),
            (
                Unique(["a", "b", "c"]),
                "the combination of a, b and c is unique. "
                "Rows missing any of these values are skipped.",
            ),
            (
                Unique("k", mostly=0.99),
                "k is unique in at least 99% of rows. Rows missing k are skipped.",
            ),
        ],
    )
    def test_describe_states_the_key(self, rule: Unique, description: str) -> None:
        assert rule.describe() == description

    @pytest.mark.parametrize(
        ("columns", "mostly", "message"),
        [
            ([], 1.0, "at least one column"),
            ([""], 1.0, "non-empty"),
            ("k", 2.0, "mostly must be between 0 and 1"),
        ],
    )
    def test_invalid_rules_fail_when_created(
        self, columns: list[str] | str, mostly: float, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            Unique(columns, mostly=mostly)

    def test_check_id_lists_the_key_columns(self) -> None:
        assert (
            Unique(["Category", "Licence No."]).check_id
            == "unique:Category,Licence No."
        )
