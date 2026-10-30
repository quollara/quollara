from datetime import date

import pytest

from quollara.core import ir
from quollara.core.rule import Outcome, Requirement, Unit
from quollara.rules import Between


class TestBetween:
    @pytest.mark.parametrize(
        ("rule", "failing"),
        [
            (Between("Ward", 1, 25), ~ir.col("Ward").between(1, 25)),
            (Between("Ward", low=1), ~ir.col("Ward").ge(1)),
            (Between("Ward", high=25), ~ir.col("Ward").le(25)),
        ],
    )
    def test_bounds_choose_the_condition(self, rule: Between, failing: ir.Expr) -> None:
        assert rule.failing_rows() == failing
        assert rule.metrics() == {
            "rows": ir.row_count(),
            "values": ir.count(ir.col("Ward")),
            "failing": ir.count_where(failing),
            "invalid": ir.count_invalid(),
            "minimum": ir.minimum(ir.col("Ward")),
            "maximum": ir.maximum(ir.col("Ward")),
        }

    def test_invalid_rows_count_against_the_share_and_never_pass(self) -> None:
        outcome = Between("Ward", 1, 25).evaluate(
            {"rows": 0, "values": 0, "failing": 0, "invalid": 2}
        )

        assert (outcome.passed, outcome.observed, outcome.message) == (
            False,
            0.0,
            "no valid values",
        )

    def test_failure_message_reports_the_values_found(self) -> None:
        outcome = Between("Ward", 1, 25).evaluate(
            {"rows": 13, "values": 10, "failing": 2, "minimum": 0, "maximum": 99}
        )

        assert outcome == Outcome(
            passed=False,
            observed=0.8,
            unit=Unit.SHARE,
            required=Requirement(minimum=1.0),
            failing=2,
            skipped=3,
            missing_columns=("Ward",),
            message="2 of 10 values are outside [1, 25]; values range from 0 to 99",
        )

    @pytest.mark.parametrize(
        ("rule", "message"),
        [
            (
                Between("Issued", low=date(2000, 1, 1)),
                "1 of 4 values are below 2000-01-01",
            ),
            (Between("Grade", high="M"), "1 of 4 values are above 'M'"),
        ],
    )
    def test_one_sided_messages(self, rule: Between, message: str) -> None:
        outcome = rule.evaluate(
            {"rows": 4, "values": 4, "failing": 1, "minimum": "a", "maximum": "z"}
        )

        assert outcome.message is not None
        assert outcome.message.startswith(message)

    def test_passing_message_has_no_range(self) -> None:
        outcome = Between("Ward", 1, 25).evaluate(
            {"rows": 10, "values": 10, "failing": 0, "minimum": 1, "maximum": 25}
        )

        assert outcome.message == "0 of 10 values are outside [1, 25]"

    def test_mostly_boundary(self) -> None:
        rule = Between("Ward", 1, 25, mostly=0.98)

        assert rule.evaluate(
            {"rows": 50, "values": 50, "failing": 1, "minimum": 0, "maximum": 1}
        ).passed
        assert not rule.evaluate(
            {"rows": 50, "values": 50, "failing": 2, "minimum": 0, "maximum": 1}
        ).passed

    def test_no_rows_passes_vacuously(self) -> None:
        outcome = Between("Ward", 1, 25).evaluate(
            {"rows": 0, "values": 0, "failing": 0, "minimum": None, "maximum": None}
        )

        assert outcome == Outcome.vacuous_pass("no values to check", skipped=0)

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (Between("Ward", 1, 25), "Ward is between 1 and 25"),
            (Between("Issued", low=date(2000, 1, 1)), "Issued is at least 2000-01-01"),
            (
                Between("Fee", high=100, mostly=0.9),
                "Fee is at most 100 in at least 90% of present values",
            ),
        ],
    )
    def test_describe_states_the_bounds(self, rule: Between, description: str) -> None:
        assert rule.describe() == description

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({}, "needs a low bound, a high bound, or both"),
            ({"low": 25, "high": 1}, "bounds are reversed"),
            ({"low": float("nan")}, "cannot be NaN"),
            ({"low": 1, "mostly": -0.1}, "mostly must be between 0 and 1"),
        ],
    )
    def test_invalid_rules_fail_when_created(
        self, kwargs: dict[str, object], message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            Between("Ward", **kwargs)  # type: ignore[arg-type]

    def test_check_id(self) -> None:
        assert Between("Ward", 1, 25).check_id == "between:Ward"
