import pytest

from quollara.core import ir
from quollara.core.rule import Outcome, Requirement, Unit
from quollara.rules import NotMatches


def _match(count: int) -> str:
    """The verb for a count, as the message writes it."""
    return "matches" if count == 1 else "match"


TEST = r"^TEST-"


class TestNotMatches:
    def test_metrics_and_failing_rows(self) -> None:
        rule = NotMatches("coupon", TEST)
        matching = ir.col("coupon").matches(TEST)

        assert rule.metrics() == {
            "rows": ir.row_count(),
            "values": ir.count(ir.col("coupon")),
            "failing": ir.count_where(matching),
            "invalid": ir.count_invalid(),
        }
        assert rule.failing_rows() == matching

    @pytest.mark.parametrize(
        ("failing", "mostly", "passed", "share"),
        [(0, 1.0, True, 1.0), (1, 1.0, False, 0.98), (1, 0.98, True, 0.98)],
    )
    def test_passes_when_the_share_not_matching_reaches_mostly(
        self, failing: int, mostly: float, passed: bool, share: float
    ) -> None:
        outcome = NotMatches("coupon", TEST, mostly=mostly).evaluate(
            {"rows": 53, "values": 50, "failing": failing}
        )

        assert outcome == Outcome(
            passed=passed,
            observed=share,
            unit=Unit.SHARE,
            required=Requirement(minimum=mostly),
            failing=failing,
            skipped=3,
            missing_columns=("coupon",),
            message=f"{failing} of 50 values {_match(failing)} '^TEST-'",
        )

    def test_no_present_values_passes_vacuously_skipping_every_row(self) -> None:
        outcome = NotMatches("coupon", TEST).evaluate(
            {"rows": 3, "values": 0, "failing": 0}
        )

        assert outcome == Outcome.vacuous_pass(
            "no values to check", skipped=3, missing_columns=["coupon"]
        )

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (NotMatches("c", TEST), "c does not match '^TEST-'"),
            (
                NotMatches("c", TEST, mostly=0.9),
                "c does not match '^TEST-' in at least 90% of present values",
            ),
            (NotMatches("c", r"\[x\]"), r"c does not match '\[x\]'"),
        ],
    )
    def test_describe_shows_the_pattern_as_written(
        self, rule: NotMatches, description: str
    ) -> None:
        assert rule.describe() == f"{description}. Rows missing c are skipped."

    @pytest.mark.parametrize(
        ("pattern", "message"),
        [("(?=A)", "which regex engines interpret differently"), ("(", "not valid")],
    )
    def test_patterns_are_those_of_matches(self, pattern: str, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            NotMatches("c", pattern)

    def test_check_id(self) -> None:
        assert NotMatches("coupon", TEST).check_id == "not_matches:coupon"
