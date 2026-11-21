import math

import pytest

from quollara.core import ir
from quollara.core.rule import Outcome, Requirement, Unit
from quollara.rules import Satisfies


def _do(count: int) -> str:
    """The verb for a count, as the message writes it."""
    return "does" if count == 1 else "do"


c = ir.col


SHIPPED_AFTER = c("shipped_at").ge(c("created_at"))


class TestSatisfies:
    def test_metrics_count_rows_failing_undecided_and_each_missing_column(self) -> None:
        undecided = SHIPPED_AFTER.is_null()

        assert Satisfies(SHIPPED_AFTER).metrics() == {
            "rows": ir.row_count(),
            "failing": ir.count_where(~SHIPPED_AFTER),
            "undecided": ir.count_where(undecided),
            "invalid": ir.count_invalid(),
            "missing_0": ir.count_where(undecided & c("shipped_at").is_null()),
            "missing_1": ir.count_where(undecided & c("created_at").is_null()),
        }

    def test_failing_rows_are_where_the_condition_is_false(self) -> None:
        assert Satisfies(SHIPPED_AFTER).failing_rows() == ~SHIPPED_AFTER

    @pytest.mark.parametrize(
        ("failing", "mostly", "passed"),
        [(0, 1.0, True), (1, 1.0, False), (2, 0.98, True), (3, 0.98, False)],
    )
    def test_passes_when_the_satisfied_share_of_checked_rows_reaches_mostly(
        self, failing: int, mostly: float, passed: bool
    ) -> None:
        outcome = Satisfies(SHIPPED_AFTER, mostly=mostly).evaluate(
            {
                "rows": 110,
                "failing": failing,
                "undecided": 10,
                "missing_0": 10,
                "missing_1": 0,
            }
        )

        assert outcome == Outcome(
            passed=passed,
            observed=(100 - failing) / 100,
            unit=Unit.SHARE,
            required=Requirement(minimum=mostly),
            failing=failing,
            skipped=10,
            missing_columns=("shipped_at",),
            message=f"{failing} of 100 rows {_do(failing)} not satisfy it",
        )

    def test_nothing_skipped_names_no_columns(self) -> None:
        outcome = Satisfies(SHIPPED_AFTER).evaluate(
            {"rows": 5, "failing": 1, "undecided": 0, "missing_0": 0, "missing_1": 0}
        )

        assert (outcome.skipped, outcome.missing_columns) == (0, ())

    def test_no_rows_to_check_passes_vacuously_skipping_every_row(self) -> None:
        outcome = Satisfies(SHIPPED_AFTER).evaluate(
            {"rows": 2, "failing": 0, "undecided": 2, "missing_0": 1, "missing_1": 2}
        )

        assert outcome == Outcome.vacuous_pass(
            "no rows to check", skipped=2, missing_columns=["shipped_at", "created_at"]
        )

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (Satisfies(SHIPPED_AFTER), "shipped_at ≥ created_at"),
            (
                Satisfies(c("quantity").gt(0), mostly=0.99),
                "quantity > 0 in at least 99% of rows",
            ),
            (Satisfies(c("sku").str_len().eq(8)), "length of sku is 8"),
        ],
    )
    def test_describe_says_the_condition_in_words(
        self, rule: Satisfies, description: str
    ) -> None:
        assert (
            rule.describe() == f"{description}. "
            "Rows are skipped if a missing value leaves the condition undecided."
        )

    def test_the_check_id_lists_the_condition_s_columns(self) -> None:
        assert Satisfies(SHIPPED_AFTER).check_id == "satisfies:shipped_at,created_at"

    def test_a_condition_that_is_not_an_expression_fails_when_created(self) -> None:
        with pytest.raises(TypeError, match=r"compare with \.eq\(\), not =="):
            Satisfies(c("status") == "paid")  # type: ignore[arg-type,comparison-overlap]

    @pytest.mark.parametrize("mostly", [-0.1, 1.5, math.nan])
    def test_mostly_outside_zero_to_one_is_rejected(self, mostly: float) -> None:
        with pytest.raises(ValueError, match="mostly must be between 0 and 1"):
            Satisfies(SHIPPED_AFTER, mostly=mostly)

    def test_mostly_is_keyword_only(self) -> None:
        with pytest.raises(TypeError):
            Satisfies(SHIPPED_AFTER, 0.5)  # type: ignore[arg-type,call-arg]
