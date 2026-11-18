import pytest

from quollara.core import ir
from quollara.core.rule import Outcome, Requirement, Unit
from quollara.rules import LengthBetween

LENGTH = ir.col("sku").str_len()


class TestLengthBetween:
    @pytest.mark.parametrize(
        ("rule", "failing"),
        [
            (LengthBetween("sku", 8, 8), ~LENGTH.between(8, 8)),
            (LengthBetween("sku", 1, 40), ~LENGTH.between(1, 40)),
            (LengthBetween("sku", low=1), LENGTH.lt(1)),
            (LengthBetween("sku", high=40), LENGTH.gt(40)),
        ],
        ids=["exact", "range", "low", "high"],
    )
    def test_bounds_choose_the_condition(
        self, rule: LengthBetween, failing: ir.Expr
    ) -> None:
        assert rule.failing_rows() == failing
        assert rule.metrics() == {
            "rows": ir.row_count(),
            "values": ir.count(ir.col("sku")),
            "failing": ir.count_where(failing),
            "invalid": ir.count_invalid(),
            "shortest": ir.minimum(LENGTH),
            "longest": ir.maximum(LENGTH),
        }

    def test_failure_message_reports_the_lengths_found(self) -> None:
        outcome = LengthBetween("sku", 8, 8).evaluate(
            {"rows": 12, "values": 10, "failing": 2, "shortest": 6, "longest": 9}
        )

        assert outcome == Outcome(
            passed=False,
            observed=0.8,
            unit=Unit.SHARE,
            required=Requirement(minimum=1.0),
            failing=2,
            skipped=2,
            missing_columns=("sku",),
            message=(
                "2 of 10 values do not have 8 characters; lengths range from 6 to 9"
            ),
        )

    @pytest.mark.parametrize(
        ("rule", "description", "message"),
        [
            (
                LengthBetween("sku", 8, 8),
                "sku has exactly 8 characters",
                "0 of 4 values do not have 8 characters",
            ),
            (
                LengthBetween("sku", 1, 40),
                "sku has 1 to 40 characters",
                "0 of 4 values do not have 1 to 40 characters",
            ),
            (
                LengthBetween("sku", low=1),
                "sku has at least 1 character",
                "0 of 4 values have fewer than 1 character",
            ),
            (
                LengthBetween("sku", high=1, mostly=0.5),
                "sku has at most 1 character in at least 50% of present values",
                "0 of 4 values have more than 1 character",
            ),
        ],
        ids=["exact", "range", "low", "high"],
    )
    def test_describe_and_message_say_the_length(
        self, rule: LengthBetween, description: str, message: str
    ) -> None:
        outcome = rule.evaluate(
            {"rows": 4, "values": 4, "failing": 0, "shortest": 1, "longest": 1}
        )

        assert rule.describe() == f"{description}. Rows missing sku are skipped."
        assert outcome.message == message

    def test_no_present_values_passes_vacuously_skipping_every_row(self) -> None:
        outcome = LengthBetween("sku", 8, 8).evaluate(
            {"rows": 2, "values": 0, "failing": 0, "shortest": None, "longest": None}
        )

        assert outcome == Outcome.vacuous_pass(
            "no values to check", skipped=2, missing_columns=["sku"]
        )

    @pytest.mark.parametrize(
        ("kwargs", "error", "message"),
        [
            ({}, ValueError, "needs a low bound, a high bound, or both"),
            ({"low": 9, "high": 8}, ValueError, "bounds are reversed"),
            ({"low": -1}, ValueError, "low must not be negative"),
            ({"high": 2.5}, TypeError, "high must be a whole number"),
            ({"low": True}, TypeError, "low must be a whole number"),
            ({"low": 1, "mostly": 2.0}, ValueError, "mostly must be between 0 and 1"),
        ],
    )
    def test_invalid_rules_fail_when_created(
        self, kwargs: dict[str, object], error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            LengthBetween("sku", **kwargs)  # type: ignore[arg-type]

    def test_check_id(self) -> None:
        assert LengthBetween("sku", 8, 8).check_id == "length_between:sku"
