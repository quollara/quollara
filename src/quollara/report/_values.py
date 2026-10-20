"""How result values are shown in reports for people.

Numbers are shown plainly, without locale-specific grouping, and shares as
percentages. A float is shown with as few significant digits as it can be
without contradicting the check's status: a failing share of 0.99999 is never
shown as ``100%`` beside a required ``100%``.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import assert_never

from quollara.core.result import Requirement, Scalar, Unit

MISSING = "—"

_MIN_DIGITS = 4
# At 17 significant digits, a float's text reads back as exactly that float.
_MAX_DIGITS = 17

type _Number = int | float | Decimal


def shown(value: Scalar) -> str:
    """Returns the text for a value shown on its own.

    Args:
        value: An observed, required, or counted value.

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


def shown_measure(
    observed: Scalar, unit: Unit | None, required: Requirement | None
) -> tuple[str, str]:
    """Returns the texts for a check's observed value and its required range.

    A share is shown as a percentage. A range is shown as ``≥ 98%``,
    ``≤ 5``, ``10 to 20``, or one value when both ends are equal; a share
    required to be at least 100% is shown as ``100%``. When the values are
    finite numbers, floats gain significant digits until the observed text
    compares with each end's text as the values do: the observed value never
    looks inside a range it is outside of, or the reverse, and a value that
    is not whole never looks whole.

    Args:
        observed: The value the check observed.
        unit: What kind of quantity the values are.
        required: The range the observed value had to be in, if any.

    Returns:
        The observed and required texts; ``—`` for no value or no range.
    """
    minimum = required.minimum if required is not None else None
    maximum = required.maximum if required is not None else None
    present = [value for value in (observed, minimum, maximum) if value is not None]
    numbers = [_finite_number(value) for value in present]
    share = unit is Unit.SHARE
    texts: list[str]
    if present and all(number is not None for number in numbers):
        finite = [number for number in numbers if number is not None]
        texts = list(_numbers(*finite, scale=100 if share else 1))
        if share:
            texts = [f"{text}%" for text in texts]
    else:
        texts = [shown(value) for value in present]
    shown_values = iter(texts)
    observed_text = next(shown_values) if observed is not None else MISSING
    low = next(shown_values) if minimum is not None else None
    high = next(shown_values) if maximum is not None else None
    if share and minimum == 1 and maximum is None:
        high = low  # a share is at most 100%, so this requires exactly 100%
    return observed_text, _range(low, high)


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


def _range(low: str | None, high: str | None) -> str:
    if low is None and high is None:
        return MISSING
    if low is None:
        return f"≤ {high}"
    if high is None:
        return f"≥ {low}"
    if low == high:
        return low
    return f"{low} to {high}"


def _numbers(*values: _Number, scale: int = 1) -> tuple[str, ...]:
    # Scaling keeps the values' order, so texts are checked against the
    # values themselves; the scaled value decides only whether a text may
    # look whole, so a threshold of 0.98 is shown as 98, not as the float's
    # 17-digit expansion.
    scaled = tuple(value * scale for value in values)
    for digits in range(_MIN_DIGITS, _MAX_DIGITS + 1):
        texts = tuple(_number_text(value, digits) for value in scaled)
        if _faithful(values, scaled, texts):
            return texts
    # Distinct values that scaling made equal: exact decimal texts.
    return tuple(_exact(Decimal(value) * scale) for value in values)


def _exact(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _number_text(value: _Number, digits: int) -> str:
    if not isinstance(value, float):
        return str(value)
    # Enough digits for the whole part, so 12345.6 is not shown as 1.235e+04.
    whole_digits = len(f"{abs(value):.0f}")
    return format(value, f".{min(max(digits, whole_digits), _MAX_DIGITS)}g")


def _faithful(
    values: tuple[_Number, ...], scaled: tuple[_Number, ...], texts: tuple[str, ...]
) -> bool:
    exact = [Decimal(value) for value in values]
    displayed = [Decimal(text) for text in texts]
    for value, text in zip(scaled, displayed, strict=True):
        if not _is_whole(Decimal(value)) and _is_whole(text):
            return False
    # The first value is compared with each of the others: an observed
    # value with each end of its range.
    return all(
        _order(exact[0], other) == _order(displayed[0], text)
        for other, text in zip(exact[1:], displayed[1:], strict=True)
    )


def _is_whole(number: Decimal) -> bool:
    return number == number.to_integral_value()


def _order(first: Decimal, second: Decimal) -> int:
    return (first > second) - (first < second)
