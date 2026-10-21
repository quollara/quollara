import math
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

import quollara as qa
from quollara.core.result import Requirement, Scalar, Unit

from .results import check, run_result

SHARE, COUNT = Unit.SHARE, Unit.COUNT


def displayed(
    observed: Scalar, unit: Unit | None = None, required: Requirement | None = None
) -> tuple[str, str]:
    """Returns the Observed and Required cells of a one-check report."""
    result = run_result(
        check("c", observed=observed, unit=unit, required=required, failing_count=None)
    )
    lines = qa.report.to_text(result, width=200).splitlines()
    header = next(line for line in lines if line.startswith("Status"))
    row = next(line for line in lines if line.split()[1:2] == ["c"])
    # Numbers are right-aligned, so each cell ends where its heading ends.
    observed_end = header.index("Observed") + len("Observed")
    required_end = header.index("Required") + len("Required")
    start = row.index(" c ") + len(" c ")
    return row[start:observed_end].strip(), row[observed_end:required_end].strip()


def number(text: str) -> Decimal:
    """Returns the number in a cell, without its comparison or percent sign."""
    return Decimal(text.removeprefix("≥ ").removeprefix("≤ ").removesuffix("%"))


def order(first: Decimal, second: Decimal) -> int:
    return (first > second) - (first < second)


def is_whole(value: Decimal) -> bool:
    return value == value.to_integral_value()


finite = st.floats(allow_nan=False, allow_infinity=False)


shares = st.floats(0, 1)


@st.composite
def neighbours(
    draw: st.DrawFn, values: st.SearchStrategy[float]
) -> tuple[float, float]:
    value = draw(values)
    other = value
    for _ in range(draw(st.integers(0, 3))):
        other = math.nextafter(other, math.inf)
    pair = (value, other)
    return pair if draw(st.booleans()) else (other, value)


numbers: st.SearchStrategy[Any] = finite | st.integers(-(10**20), 10**20)


pairs = (
    st.tuples(finite, numbers)
    | neighbours(finite)
    | st.tuples(st.floats(0.999, 1.0), st.sampled_from([1.0, 1, 0.999]))
)


share_pairs = (
    st.tuples(shares, shares)
    | neighbours(st.floats(0, 0.99)).filter(lambda pair: max(pair) <= 1)
    | st.tuples(st.floats(0.97, 1.0), st.sampled_from([0.98, 0.99, 0.999, 1.0, 1]))
)


class TestShownMeasure:
    @pytest.mark.parametrize(
        ("observed", "unit", "required", "shown"),
        [
            (9976 / 9988, SHARE, Requirement(1.0), ("99.88%", "100%")),
            (0.99999, SHARE, Requirement(1.0), ("99.999%", "100%")),
            (1.0, SHARE, Requirement(1), ("100%", "100%")),
            (0.979996, SHARE, Requirement(0.98), ("97.9996%", "≥ 98%")),
            (0.84999, SHARE, Requirement(0.85), ("84.999%", "≥ 85%")),
            (0.85, SHARE, Requirement(0.85), ("85%", "≥ 85%")),
            (0.0, SHARE, Requirement(0.5), ("0%", "≥ 50%")),
            # Distinct shares that are one number in percent: shown exactly.
            (
                0.007000000000000001,
                SHARE,
                Requirement(0.007),
                ("0.700000000000000101307850997%", "≥ 0.7000000000000000145716771982%"),
            ),
            (0.5, SHARE, Requirement(0.25, 0.75), ("50%", "25% to 75%")),
            (None, SHARE, Requirement(0.98), ("—", "≥ 98%")),
            (160046, COUNT, Requirement(1), ("160046", "≥ 1")),
            (5, COUNT, Requirement(10, 20), ("5", "10 to 20")),
            (7, COUNT, Requirement(None, 5), ("7", "≤ 5")),
            (3, COUNT, Requirement(3, 3), ("3", "3")),
            (12345.6, None, None, ("12345.6", "—")),
            (1234567.0, None, None, ("1234567", "—")),
            (Decimal("12.50"), None, Requirement(Decimal("12.5")), ("12.50", "≥ 12.5")),
            (math.nan, None, None, ("NaN", "—")),
            (-math.inf, None, Requirement(maximum=0), ("-Infinity", "≤ 0")),
            (True, None, Requirement(True, True), ("True", "True")),
            (
                date(2026, 10, 20),
                None,
                Requirement(minimum=date(2026, 10, 13)),
                ("2026-10-20", "≥ 2026-10-13"),
            ),
            (
                datetime(2026, 10, 19, 14, 30, tzinfo=UTC),
                None,
                None,
                ("2026-10-19T14:30:00+00:00", "—"),
            ),
            (time(14, 30), None, None, ("14:30:00", "—")),
            (
                timedelta(hours=1, minutes=30, milliseconds=500),
                None,
                Requirement(timedelta(0), timedelta(days=1)),
                ("1 h 30 min 0.5 s", "0 s to 24 h"),
            ),
            (None, None, None, ("—", "—")),
        ],
        ids=repr,
    )
    def test_values_and_ranges_are_shown_plainly(
        self,
        observed: Scalar,
        unit: Unit | None,
        required: Requirement | None,
        shown: tuple[str, str],
    ) -> None:
        assert displayed(observed, unit, required) == shown

    @given(pairs)
    def test_numbers_and_their_minimum_display_in_the_same_order(
        self,
        pair: tuple[float, float],
    ) -> None:
        observed, minimum = pair

        shown = displayed(observed, required=Requirement(minimum=minimum))

        assert order(number(shown[0]), number(shown[1])) == order(
            Decimal(observed), Decimal(minimum)
        )

    @given(share_pairs, st.booleans())
    def test_shares_and_either_end_display_in_the_same_order(
        self, pair: tuple[float, float], as_maximum: bool
    ) -> None:
        observed, end = pair
        required = Requirement(maximum=end) if as_maximum else Requirement(minimum=end)

        shown = displayed(observed, SHARE, required)

        assert shown[0].endswith("%")
        if shown[1] != "100%":  # a minimum of 100%, shown without its sign
            assert order(number(shown[0]), number(shown[1])) == order(
                Decimal(observed), Decimal(end)
            )

    @given(shares.filter(lambda share: 0 < share < 1))
    def test_a_share_strictly_between_0_and_1_never_looks_like_either(
        self,
        share: float,
    ) -> None:
        shown, _ = displayed(share, SHARE, Requirement(1.0))

        assert shown not in ("0%", "100%")

    @given(finite.filter(lambda value: not is_whole(Decimal(value))))
    def test_a_fraction_never_displays_as_a_whole_number(self, value: float) -> None:
        shown, _ = displayed(value)

        assert not is_whole(Decimal(shown))
