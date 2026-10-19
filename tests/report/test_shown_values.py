import math
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

import quollara as qa
from quollara.core.result import Scalar

from .results import check, run_result


def displayed(observed: Scalar, expected: Scalar = None) -> tuple[str, str]:
    """Returns the Observed and Expected cells of a one-check report."""
    result = run_result(
        check("c", observed=observed, expected=expected, failing_count=None)
    )
    lines = qa.report.to_text(result).splitlines()
    header = next(line for line in lines if line.startswith("Status"))
    row = next(line for line in lines if line.split()[1:2] == ["c"])
    # Numbers are right-aligned, so each cell ends where its heading ends.
    observed_end = header.index("Observed") + len("Observed")
    expected_end = header.index("Expected") + len("Expected")
    start = row.index(" c ") + len(" c ")
    return row[start:observed_end].strip(), row[observed_end:expected_end].strip()


def order(first: Decimal, second: Decimal) -> int:
    return (first > second) - (first < second)


def is_whole(number: Decimal) -> bool:
    return number == number.to_integral_value()


@pytest.mark.parametrize(
    ("observed", "expected", "shown"),
    [
        (9976 / 9988, 1.0, ("0.9988", "1")),
        (0.99999, 1.0, ("0.99999", "1")),
        (0.979996, 0.98, ("0.979996", "0.98")),
        (12345.6, None, ("12345.6", "—")),
        (1234567.0, None, ("1234567", "—")),
        (10000, "at least 1", ("10000", "at least 1")),
        (Decimal("12.50"), Decimal("12.5"), ("12.50", "12.5")),
        (math.nan, math.inf, ("NaN", "Infinity")),
        (-math.inf, None, ("-Infinity", "—")),
        (True, False, ("True", "False")),
        (
            date(2026, 10, 19),
            datetime(2026, 10, 19, 14, 30, tzinfo=UTC),
            ("2026-10-19", "2026-10-19T14:30:00+00:00"),
        ),
        (time(14, 30), None, ("14:30:00", "—")),
        (
            timedelta(hours=1, minutes=30, milliseconds=500),
            timedelta(0),
            ("1 h 30 min 0.5 s", "0 s"),
        ),
        (-timedelta(seconds=2), timedelta(days=1), ("-2 s", "24 h")),
        (None, None, ("—", "—")),
    ],
    ids=repr,
)
def test_values_are_shown_plainly(
    observed: Scalar, expected: Scalar, shown: tuple[str, str]
) -> None:
    assert displayed(observed, expected) == shown


finite = st.floats(allow_nan=False, allow_infinity=False)


@st.composite
def neighbours(draw: st.DrawFn) -> tuple[float, float]:
    value = draw(finite)
    other = value
    for _ in range(draw(st.integers(0, 3))):
        other = math.nextafter(other, math.inf)
    pair = (value, other)
    return pair if draw(st.booleans()) else (other, value)


numbers: st.SearchStrategy[Any] = finite | st.integers(-(10**20), 10**20)
pairs = (
    st.tuples(finite, numbers)
    | neighbours()
    | st.tuples(st.floats(0.999, 1.0), st.sampled_from([1.0, 1, 0.999]))
)


@given(pairs)
def test_numbers_display_in_the_same_order_as_their_values(
    pair: tuple[float, float],
) -> None:
    observed, expected = pair

    shown = displayed(observed, expected)

    assert order(Decimal(shown[0]), Decimal(shown[1])) == order(
        Decimal(observed), Decimal(expected)
    )


@given(finite.filter(lambda value: not is_whole(Decimal(value))))
def test_a_fraction_never_displays_as_a_whole_number(value: float) -> None:
    shown, _ = displayed(value)

    assert not is_whole(Decimal(shown))
