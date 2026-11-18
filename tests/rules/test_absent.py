import pytest

import quollara as qa
from quollara.core import ir
from quollara.core.rule import Outcome
from quollara.rules import Absent


class TestAbsent:
    def test_nan_can_count_as_absent(self) -> None:
        rule = Absent("price", mostly=0.5, nan_is_missing=True)
        preview = qa.testing.evaluate(
            rule, [{"price": p} for p in (None, float("nan"), 0.0, float("inf"))]
        )
        assert preview.verdicts == ("passes", "passes", "fails", "fails")
        assert (preview.outcome.observed, preview.outcome.skipped) == (0.5, 0)
        assert (
            rule.describe()
            == "price is missing in at least 50% of rows. NaN counts as missing."
        )

    def test_nan_policy_requires_a_boolean(self) -> None:
        with pytest.raises(TypeError, match="nan_is_missing must be a bool"):
            Absent("price", nan_is_missing="false")  # type: ignore[arg-type]

    def test_a_row_fails_where_the_column_has_a_value(self) -> None:
        rule = Absent("cancel_reason")

        assert rule.failing_rows() == ir.col("cancel_reason").is_not_null()
        assert rule.metrics() == {
            "rows": ir.row_count(),
            "failing": ir.count_where(ir.col("cancel_reason").is_not_null()),
            "invalid": ir.count_invalid(),
        }

    def test_it_judges_missing_values_so_skips_no_row(self) -> None:
        outcome = Absent("cancel_reason").evaluate({"rows": 9, "failing": 3})

        assert (outcome.passed, outcome.failing, outcome.skipped) == (False, 3, 0)
        assert outcome.message == "3 of 9 rows have cancel_reason"

    def test_no_rows_passes_vacuously(self) -> None:
        outcome = Absent("cancel_reason").evaluate({"rows": 0, "failing": 0})

        assert outcome == Outcome.vacuous_pass("no rows to check", skipped=0)

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (Absent("cancel_reason"), "cancel_reason is missing"),
            (
                Absent("cancel_reason", where=ir.col("status").ne("cancelled")),
                "For rows where status is not 'cancelled', cancel_reason is missing",
            ),
            (Absent("note", mostly=0.9), "note is missing in at least 90% of rows"),
        ],
    )
    def test_describe_says_the_column_is_missing(
        self, rule: Absent, description: str
    ) -> None:
        assert rule.describe() == description

    def test_check_id(self) -> None:
        assert Absent("cancel_reason").check_id == "absent:cancel_reason"
