import math

import pytest

from quollara.core import ir
from quollara.core.rule import Outcome, Requirement, Unit
from quollara.rules import Matches


def _do(count: int) -> str:
    """The verb for a count, as the message writes it."""
    return "does" if count == 1 else "do"


PHONE = r"^[0-9]{10}$"


class TestMatches:
    def test_metrics_count_rows_values_and_mismatches(self) -> None:
        assert Matches("Business Phone", PHONE).metrics() == {
            "rows": ir.row_count(),
            "values": ir.count(ir.col("Business Phone")),
            "failing": ir.count_where(~ir.col("Business Phone").matches(PHONE)),
            "invalid": ir.count_invalid(),
        }

    def test_failing_rows_are_the_mismatches(self) -> None:
        assert Matches("p", PHONE).failing_rows() == ~ir.col("p").matches(PHONE)

    @pytest.mark.parametrize(
        ("values", "failing", "mostly", "passed", "share"),
        [
            pytest.param(100, 0, 1.0, True, 1.0, id="all_match"),
            pytest.param(100, 1, 1.0, False, 0.99, id="one_mismatch"),
            pytest.param(50, 1, 0.98, True, 0.98, id="exactly_at_mostly"),
            pytest.param(50, 2, 0.98, False, 0.96, id="one_too_many"),
        ],
    )
    def test_passes_when_the_matching_share_reaches_mostly(
        self, values: int, failing: int, mostly: float, passed: bool, share: float
    ) -> None:
        outcome = Matches("p", PHONE, mostly=mostly).evaluate(
            {"rows": values + 7, "values": values, "failing": failing}
        )

        assert outcome == Outcome(
            passed=passed,
            observed=share,
            unit=Unit.SHARE,
            required=Requirement(minimum=mostly),
            failing=failing,
            skipped=7,
            missing_columns=("p",),
            message=f"{failing} of {values} values {_do(failing)} not match",
        )

    def test_rows_without_a_value_are_skipped_not_judged(self) -> None:
        outcome = Matches("p", PHONE).evaluate({"rows": 10, "values": 10, "failing": 1})

        assert (outcome.skipped, outcome.missing_columns) == (0, ())

    def test_no_present_values_passes_vacuously_skipping_every_row(self) -> None:
        outcome = Matches("p", PHONE).evaluate({"rows": 3, "values": 0, "failing": 0})

        assert outcome == Outcome.vacuous_pass(
            "no values to check", skipped=3, missing_columns=["p"]
        )

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (Matches("p", "^A"), "p matches '^A'"),
            (
                Matches("p", "^A", mostly=0.98),
                "p matches '^A' in at least 98% of present values",
            ),
        ],
    )
    def test_describe_states_the_rule(self, rule: Matches, description: str) -> None:
        assert rule.describe() == f"{description}. Rows missing p are skipped."

    @pytest.mark.parametrize(
        ("pattern", "mostly", "message"),
        [
            ("(?=A)", 1.0, "which regex engines interpret differently"),
            ("(", 1.0, "is not valid"),
            ("^A", 1.5, "mostly must be between 0 and 1"),
            ("^A", math.nan, "mostly must be between 0 and 1"),
        ],
    )
    def test_invalid_rules_fail_when_created(
        self, pattern: str, mostly: float, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            Matches("p", pattern, mostly=mostly)

    def test_check_id(self) -> None:
        assert Matches("Business Phone", PHONE).check_id == "matches:Business Phone"

    @pytest.mark.parametrize(
        ("pattern", "description"),
        [
            (r"^\+?1 [0-9]{3}$", r"phone matches '^\+?1 [0-9]{3}$'"),
            (r"^it's$", r"""phone matches "^it's$" """.rstrip()),
        ],
        ids=["backslashes", "a single quote"],
    )
    def test_the_description_shows_the_pattern_as_written(
        self, pattern: str, description: str
    ) -> None:
        # Regression: descriptions showed repr(), doubling every backslash, so a
        # pattern copied from a report was a different pattern.
        assert (
            Matches("phone", pattern).describe()
            == f"{description}. Rows missing phone are skipped."
        )
