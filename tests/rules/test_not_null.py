import math

import pytest

from quollara.core import ir
from quollara.core.result import Severity
from quollara.core.rule import Outcome, Requirement, Unit
from quollara.rules import NotNull


def test_metrics_count_rows_and_nulls() -> None:
    assert NotNull("Ward").metrics() == {
        "rows": ir.row_count(),
        "nulls": ir.count_where(ir.col("Ward").is_null()),
    }


@pytest.mark.parametrize(
    ("rows", "nulls", "mostly", "passed", "share"),
    [
        pytest.param(10, 0, 1.0, True, 1.0, id="no_nulls"),
        pytest.param(10, 3, 1.0, False, 0.7, id="some_nulls"),
        pytest.param(50, 1, 0.98, True, 0.98, id="exactly_at_mostly"),
        pytest.param(50, 2, 0.98, False, 0.96, id="one_null_too_many"),
        pytest.param(4, 4, 0.0, True, 0.0, id="mostly_zero_allows_all_nulls"),
    ],
)
def test_passes_when_the_non_null_share_reaches_mostly(
    rows: int, nulls: int, mostly: float, passed: bool, share: float
) -> None:
    outcome = NotNull("Ward", mostly=mostly).evaluate({"rows": rows, "nulls": nulls})

    assert outcome == Outcome(
        passed=passed,
        observed=share,
        unit=Unit.SHARE,
        required=Requirement(minimum=mostly),
        failing_count=nulls,
        message=f"{nulls} of {rows} rows are null",
    )


def test_message_prints_counts_without_locale_grouping() -> None:
    outcome = NotNull("Licence No.").evaluate({"rows": 160_039, "nulls": 3})

    assert outcome.message == "3 of 160039 rows are null"


def test_dataset_without_rows_passes_vacuously() -> None:
    outcome = NotNull("Ward").evaluate({"rows": 0, "nulls": 0})

    assert outcome == Outcome.vacuous_pass("the dataset has no rows")


@pytest.mark.parametrize("mostly", [-0.1, 1.1, math.nan])
def test_mostly_outside_zero_to_one_is_rejected(mostly: float) -> None:
    with pytest.raises(ValueError, match="mostly must be between 0 and 1"):
        NotNull("Ward", mostly=mostly)


@pytest.mark.parametrize(
    ("rule", "description"),
    [
        (NotNull("Licence No."), "Licence No. has no null values"),
        (NotNull("Ward", mostly=0.5), "Ward is non-null in at least 50% of rows"),
        (NotNull("Ward", mostly=0.985), "Ward is non-null in at least 98.5% of rows"),
    ],
)
def test_describe_states_the_rule(rule: NotNull, description: str) -> None:
    assert rule.describe() == description


def test_identity_and_severity() -> None:
    assert NotNull("Licence No.").check_id == "not_null:Licence No."
    assert NotNull("Licence No.", name="licence_present").check_id == "licence_present"
    assert NotNull("Ward", severity=Severity.WARN).severity is Severity.WARN


def test_failing_rows_are_the_null_rows() -> None:
    assert NotNull("Ward").failing_rows() == ir.col("Ward").is_null()
