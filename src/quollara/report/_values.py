"""How result values are shown in reports for people.

Numbers are shown plainly, without locale-specific grouping. A float is shown
with as few significant digits as it can be without contradicting the check's
status: a failing share of 0.99999 is never shown as ``1`` beside an expected
``1``.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import assert_never

from quollara.core.result import Scalar

MISSING = "—"

_MIN_DIGITS = 4
# At 17 significant digits, a float's text reads back as exactly that float.
_MAX_DIGITS = 17

type _Number = int | float | Decimal


def shown(value: Scalar) -> str:
    """Returns the text for a value shown on its own.

    Args:
        value: An observed, expected, or counted value.

    Returns:
        The value as text: plain digits for numbers, ISO 8601 for dates and
        times, and the same ``NaN`` and ``Infinity`` spellings as the JSON
        report.
    """
    if (number := _finite_number(value)) is not None:
        return _numbers(number)[0]
    match value:
        case None:
            return MISSING
        case float() if math.isnan(value):
            return "NaN"
        case float():
            return "Infinity" if value > 0 else "-Infinity"
        case bool() | int() | Decimal():
            return str(value)
        case datetime() | date() | time():
            return value.isoformat()
        case timedelta():
            return duration(value)
        case str():
            return value
        case _:
            assert_never(value)


def shown_pair(observed: Scalar, expected: Scalar) -> tuple[str, str]:
    """Returns the texts for a check's observed and expected values.

    When both are finite numbers, floats gain significant digits until the
    texts compare the same way as the values: unequal values never look
    alike, and the smaller never looks larger.

    Args:
        observed: The value the check observed.
        expected: The value or threshold the check expected.

    Returns:
        The observed and expected texts.
    """
    first, second = _finite_number(observed), _finite_number(expected)
    if first is None or second is None:
        return shown(observed), shown(expected)
    observed_text, expected_text = _numbers(first, second)
    return observed_text, expected_text


def duration(value: timedelta, *, places: int = 6) -> str:
    """Returns a duration in hours, minutes, and seconds.

    Every nonzero unit is shown, for example ``1 h 30 min 0.5 s``, and the
    seconds keep no trailing zeros.

    Args:
        value: The duration.
        places: Decimal places of a second to round to, from 0 to 6.

    Returns:
        The duration as text, such as ``0.42 s`` or ``2 min 5 s``.
    """
    step = timedelta(microseconds=10 ** (6 - places))
    steps, remainder = divmod(abs(value), step)
    rounded = (steps + (remainder * 2 >= step)) * step
    hours, rest = divmod(rounded, timedelta(hours=1))
    minutes, rest = divmod(rest, timedelta(minutes=1))
    seconds, micros = divmod(rest // timedelta(microseconds=1), 1_000_000)
    parts = [f"{hours} h"] if hours else []
    if minutes:
        parts.append(f"{minutes} min")
    if seconds or micros or not parts:
        parts.append(f"{f'{seconds}.{micros:06d}'.rstrip('0').rstrip('.')} s")
    sign = "-" if value < timedelta(0) and rounded else ""
    return sign + " ".join(parts)


def _finite_number(value: Scalar) -> _Number | None:
    match value:
        case bool():
            return None
        case int():
            return value
        case float() if math.isfinite(value):
            return value
        case Decimal() if value.is_finite():
            return value
        case _:
            return None


def _numbers(*values: _Number) -> tuple[str, ...]:
    texts: tuple[str, ...] = ()
    for digits in range(_MIN_DIGITS, _MAX_DIGITS + 1):
        texts = tuple(_number_text(value, digits) for value in values)
        if _faithful(values, texts):
            break
    return texts


def _number_text(value: _Number, digits: int) -> str:
    if not isinstance(value, float):
        return str(value)
    # Enough digits for the whole part, so 12345.6 is not shown as 1.235e+04.
    whole_digits = len(f"{abs(value):.0f}")
    return format(value, f".{min(max(digits, whole_digits), _MAX_DIGITS)}g")


def _faithful(values: tuple[_Number, ...], texts: tuple[str, ...]) -> bool:
    exact = [Decimal(value) for value in values]
    displayed = [Decimal(text) for text in texts]
    for value, text in zip(exact, displayed, strict=True):
        if not _is_whole(value) and _is_whole(text):
            return False
    if len(values) == 2:
        return _order(*exact) == _order(*displayed)
    return True


def _is_whole(number: Decimal) -> bool:
    return number == number.to_integral_value()


def _order(first: Decimal, second: Decimal) -> int:
    return (first > second) - (first < second)
