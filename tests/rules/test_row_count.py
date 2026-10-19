import pytest

from quollara.core import ir
from quollara.core.rule import Outcome
from quollara.rules import RowCount


def test_counts_rows_and_has_no_failing_rows() -> None:
    rule = RowCount(min=1)

    assert rule.metrics() == {"rows": ir.row_count()}
    assert rule.failing_rows() is None
    assert rule.check_id == "row_count"


@pytest.mark.parametrize(
    ("rule", "rows", "passed"),
    [
        (RowCount(min=1), 0, False),
        (RowCount(min=1), 1, True),
        (RowCount(max=10), 10, True),
        (RowCount(max=10), 11, False),
        (RowCount(min=5, max=10), 4, False),
        (RowCount(min=5, max=10), 5, True),
    ],
)
def test_passes_within_inclusive_bounds(
    rule: RowCount, rows: int, passed: bool
) -> None:
    assert rule.evaluate({"rows": rows}).passed is passed


def test_outcome_reports_the_count_and_the_bounds() -> None:
    outcome = RowCount(min=10, max=100).evaluate({"rows": 1})

    assert outcome == Outcome(
        passed=False,
        observed=1,
        expected="between 10 and 100",
        message="the dataset has 1 row",
    )


@pytest.mark.parametrize(
    ("rule", "description"),
    [
        (RowCount(min=1), "the dataset has at least 1 row"),
        (RowCount(max=5), "the dataset has at most 5 rows"),
        (RowCount(min=1, max=200_000), "the dataset has between 1 and 200,000 rows"),
    ],
)
def test_describe_states_the_bounds(rule: RowCount, description: str) -> None:
    assert rule.describe() == description


@pytest.mark.parametrize(
    ("kwargs", "error", "message"),
    [
        ({}, ValueError, "needs a min, a max, or both"),
        ({"min": -1}, ValueError, "must not be negative"),
        ({"min": 5, "max": 1}, ValueError, "is greater than max"),
        ({"min": 1.5}, TypeError, "must be an integer"),
        ({"min": True}, TypeError, "must be an integer"),
    ],
)
def test_invalid_bounds_fail_when_created(
    kwargs: dict[str, object], error: type[Exception], message: str
) -> None:
    with pytest.raises(error, match=message):
        RowCount(**kwargs)  # type: ignore[arg-type]
