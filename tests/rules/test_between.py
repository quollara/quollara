import decimal
from datetime import date

import pytest

import quollara as qa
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
        ward = ir.col("Ward")
        numbers = ir.Col("Ward", missing=ir.Markers(nan=True))
        nan = ir.IsNull(ward, nan_is_missing=True) & ~ward.is_null()
        assert rule.metrics() == {
            "rows": ir.row_count(),
            "values": ir.count(ward),
            "failing": ir.count_where(failing),
            "invalid": ir.count_invalid(),
            "minimum": ir.minimum(numbers),
            "maximum": ir.maximum(numbers),
            "not_a_number": ir.count_where(failing & nan),
        }

    @pytest.mark.parametrize(
        ("missing", "message"),
        [
            (
                [qa.NAN],
                "1 of 2 values is outside [90, 100]; values range from 87.4 to 99.1",
            ),
            (
                [],
                "2 of 3 values are outside [90, 100]: 1 of them is not a number; "
                "the numbers range from 87.4 to 99.1",
            ),
        ],
    )
    def test_a_message_names_a_nan_counted_as_a_value_in_words(
        self, missing: list[qa.Kind], message: str
    ) -> None:
        rows = [{"price": p} for p in (99.1, float("nan"), None, 87.4)]

        tried = qa.testing.evaluate(Between("price", 90, 100), rows, missing=missing)

        assert tried.outcome.message == message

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
                "1 of 4 values is below 2000-01-01",
            ),
            (Between("Grade", high="M"), "1 of 4 values is above 'M'"),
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
            (
                Between("Ward", 1, 25),
                "Ward is between 1 and 25. Rows missing Ward are skipped.",
            ),
            (
                Between("Issued", low=date(2000, 1, 1)),
                "Issued is at least 2000-01-01. Rows missing Issued are skipped.",
            ),
            (
                Between("Fee", high=100, mostly=0.9),
                "Fee is at most 100 in at least 90% of present values. "
                "Rows missing Fee are skipped.",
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

    @pytest.mark.parametrize(
        ("rule", "failing"),
        [
            (Between("Fee", low=0, include_low=False), ~ir.col("Fee").gt(0)),
            (Between("Fee", high=10, include_high=False), ~ir.col("Fee").lt(10)),
            (
                Between("Fee", 0, 10, include_high=False),
                ~(ir.col("Fee").ge(0) & ir.col("Fee").lt(10)),
            ),
            (
                Between("Fee", 0, 10, include_low=False, include_high=False),
                ~(ir.col("Fee").gt(0) & ir.col("Fee").lt(10)),
            ),
        ],
        ids=["low", "high", "half-open", "open"],
    )
    def test_an_end_left_out_excludes_its_bound(
        self, rule: Between, failing: ir.Expr
    ) -> None:
        assert rule.failing_rows() == failing

    def test_both_ends_included_keeps_the_closed_range(self) -> None:
        # The closed range is the one IR node, so its checks keep their versions.
        rule = Between("Fee", 0, 10, include_low=True, include_high=True)

        assert rule.failing_rows() == ~ir.col("Fee").between(0, 10)

    @pytest.mark.parametrize(
        ("rule", "description", "message"),
        [
            (
                Between("Fee", low=0, include_low=False),
                "Fee is greater than 0. Rows missing Fee are skipped.",
                "1 of 4 values is not greater than 0",
            ),
            (
                Between("Fee", high=10, include_high=False),
                "Fee is less than 10. Rows missing Fee are skipped.",
                "1 of 4 values is not less than 10",
            ),
            (
                Between("Fee", 0, 10, include_high=False),
                "Fee is at least 0 and less than 10. Rows missing Fee are skipped.",
                "1 of 4 values is outside [0, 10)",
            ),
            (
                Between("Fee", 0, 10, include_low=False, include_high=False),
                "Fee is greater than 0 and less than 10. Rows missing Fee are skipped.",
                "1 of 4 values is outside (0, 10)",
            ),
        ],
        ids=["low", "high", "half-open", "open"],
    )
    def test_an_end_left_out_is_said_in_words(
        self, rule: Between, description: str, message: str
    ) -> None:
        outcome = rule.evaluate(
            {"rows": 4, "values": 4, "failing": 1, "minimum": 0, "maximum": 10}
        )

        assert rule.describe() == description
        assert outcome.message == f"{message}; values range from 0 to 10"

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            (
                {"low": 5, "high": 5, "include_low": False},
                "no value is within 5 and 5 with an end left out",
            ),
            ({"high": 5, "include_low": False}, "include_low=False needs a low bound"),
            (
                {"low": 5, "include_high": False},
                "include_high=False needs a high bound",
            ),
            (
                {"low": 25, "high": 1, "include_low": False},
                "bounds are reversed",
            ),
            (
                {"low": 5, "high": 5.0, "include_low": False},
                "no value is within 5 and 5.0 with an end left out",
            ),
            (
                {"low": decimal.Decimal("5"), "high": 5, "include_high": False},
                "no value is within 5 and 5 with an end left out",
            ),
            (
                {"low": 2, "high": 1.5, "include_low": False},
                "bounds are reversed: 2 is greater than 1.5",
            ),
            (
                {"low": 0.1, "high": decimal.Decimal("0.1"), "include_low": False},
                "no value is within 0.1 and 0.1 with an end left out",
            ),
        ],
        ids=[
            "equal",
            "low-left-out-without-low",
            "high-left-out-without-high",
            "reversed",
            "equal-int-and-float",
            "equal-decimal-and-int",
            "reversed-int-and-float",
            "equal-float-and-decimal-as-written",
        ],
    )
    def test_ends_that_admit_nothing_fail_when_created(
        self, kwargs: dict[str, object], message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            Between("Fee", **kwargs)  # type: ignore[arg-type]
