import math

import pytest

import quollara as qa
from quollara.core import ir
from quollara.core.result import Severity
from quollara.core.rule import Outcome, Requirement, Unit
from quollara.rules import NotNull


def _are(count: int) -> str:
    """The verb for a count, as the message writes it."""
    return "is" if count == 1 else "are"


class TestNotNull:
    @pytest.mark.parametrize(("missing", "failing"), [([qa.NAN], (0, 1)), ([], (0,))])
    def test_a_nan_is_missing_unless_the_suite_counts_it_a_value(
        self, missing: list[qa.Kind], failing: tuple[int, ...]
    ) -> None:
        rows = [{"price": p} for p in (None, float("nan"), 0.0, float("inf"))]

        assert (
            qa.testing.evaluate(NotNull("price"), rows, missing=missing).failing
            == failing
        )

    def test_metrics_count_rows_and_missing_values(self) -> None:
        assert NotNull("Ward").metrics() == {
            "rows": ir.row_count(),
            "missing": ir.count_where(ir.col("Ward").is_null()),
            "invalid": ir.count_invalid(),
        }

    @pytest.mark.parametrize(
        ("rows", "missing", "mostly", "passed", "share"),
        [
            pytest.param(10, 0, 1.0, True, 1.0, id="none_missing"),
            pytest.param(10, 3, 1.0, False, 0.7, id="some_missing"),
            pytest.param(50, 1, 0.98, True, 0.98, id="exactly_at_mostly"),
            pytest.param(50, 2, 0.98, False, 0.96, id="one_missing_too_many"),
            pytest.param(4, 4, 0.0, True, 0.0, id="mostly_zero_allows_all_missing"),
        ],
    )
    def test_passes_when_the_share_of_present_values_reaches_mostly(
        self, rows: int, missing: int, mostly: float, passed: bool, share: float
    ) -> None:
        outcome = NotNull("Ward", mostly=mostly).evaluate(
            {"rows": rows, "missing": missing}
        )

        assert outcome == Outcome(
            passed=passed,
            observed=share,
            unit=Unit.SHARE,
            required=Requirement(minimum=mostly),
            failing=missing,
            skipped=0,
            message=f"{missing} of {rows} rows {_are(missing)} missing Ward",
        )

    def test_message_prints_counts_without_locale_grouping(self) -> None:
        outcome = NotNull("Licence No.").evaluate({"rows": 160_039, "missing": 3})

        assert outcome.message == "3 of 160039 rows are missing Licence No."

    def test_invalid_rows_count_against_the_share(self) -> None:
        outcome = NotNull("Ward").evaluate({"rows": 3, "missing": 1, "invalid": 1})

        # 2 of the 4 rows have a valid value; the invalid one is not failing.
        assert (outcome.passed, outcome.observed, outcome.failing) == (False, 0.5, 1)

    def test_dataset_without_rows_passes_vacuously(self) -> None:
        outcome = NotNull("Ward").evaluate({"rows": 0, "missing": 0})

        assert outcome == Outcome.vacuous_pass("no rows to check", skipped=0)

    def test_no_row_is_skipped_since_missing_values_are_what_it_checks(self) -> None:
        outcome = NotNull("Ward").evaluate({"rows": 10, "missing": 4})

        assert (outcome.skipped, outcome.missing_columns) == (0, ())

    @pytest.mark.parametrize("mostly", [-0.1, 1.1, math.nan])
    def test_mostly_outside_zero_to_one_is_rejected(self, mostly: float) -> None:
        with pytest.raises(ValueError, match="mostly must be between 0 and 1"):
            NotNull("Ward", mostly=mostly)

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (NotNull("Licence No."), "Licence No. has no missing values"),
            (NotNull("Ward", mostly=0.5), "Ward is present in at least 50% of rows"),
            (
                NotNull("Ward", mostly=0.985),
                "Ward is present in at least 98.5% of rows",
            ),
        ],
    )
    def test_describe_states_the_rule(self, rule: NotNull, description: str) -> None:
        assert rule.describe() == description

    def test_identity_and_severity(self) -> None:
        assert NotNull("Licence No.").check_id == "not_null:Licence No."
        assert (
            NotNull("Licence No.", name="licence_present").check_id == "licence_present"
        )
        assert NotNull("Ward", severity=Severity.WARN).severity is Severity.WARN

    def test_failing_rows_are_the_rows_missing_the_column(self) -> None:
        assert NotNull("Ward").failing_rows() == ir.col("Ward").is_null()
