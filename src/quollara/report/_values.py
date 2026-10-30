"""How result values are shown in reports for people.

Numbers are shown plainly, without locale-specific grouping, and shares as
percentages. A float is shown with as few significant digits as it can be
without contradicting the check's status: a failing share of 0.99999 is never
shown as ``100%`` beside a required ``100%``. Required values keep the
significant digits of their shortest text.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import assert_never

from quollara.core.result import Requirement, Scalar, Unit

MISSING = "—"

# Human reports use a compact prefix; records and joins retain the full hash.
_VERSION_DISPLAY_LENGTH = 12

_MIN_DIGITS = 4
# At 17 significant digits, a float's text reads back as exactly that float.
_MAX_DIGITS = 17

type _Number = int | float | Decimal


def shown_version(version: str) -> str:
    """Returns a version's compact prefix for human reports.

    Args:
        version: A full check or suite version hash.

    Returns:
        The prefix at the shared display length, for display only.
    """
    return version[:_VERSION_DISPLAY_LENGTH]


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
    is not whole never looks whole. Required ends keep the significant
    digits of their shortest text, before converting shares to percentages.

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
    ends = tuple(
        number
        for value in (minimum, maximum)
        if (number := _finite_number(value)) is not None
    )
    finite = [number for number in numbers if number is not None]
    number_texts = iter(_numbers(*finite, scale=100 if share else 1, required=ends))
    texts = [
        next(number_texts) + ("%" if share else "")
        if number is not None
        else shown(value)
        for value, number in zip(present, numbers, strict=True)
    ]
    shown_values = iter(texts)
    observed_text = next(shown_values) if observed is not None else MISSING
    low = next(shown_values) if minimum is not None else None
    high = next(shown_values) if maximum is not None else None
    if share and minimum == 1 and maximum is None:
        high = low  # a share is at most 100%, so this requires exactly 100%
    return observed_text, _range(low, high)


def rounding_only(
    observed: Scalar, unit: Unit | None, required: Requirement | None
) -> bool:
    """Reports whether a float misses a range only beyond 15 significant digits.

    Args:
        observed: The value the check observed.
        unit: The quantity's unit. Counts and shares are exact and excluded.
        required: The range the observed value had to be in, if any.

    Returns:
        True if a finite float is outside a numeric end but has the same
        text at 15 significant digits. This identifies a possible rounding
        difference; it does not change the check's status or apply a tolerance.
    """
    if (
        not isinstance(observed, float)
        or not math.isfinite(observed)
        or unit in (Unit.COUNT, Unit.SHARE)
        or required is None
    ):
        return False
    low = _finite_number(required.minimum)
    high = _finite_number(required.maximum)
    if low is not None and observed < low:
        missed = low
    elif high is not None and observed > high:
        missed = high
    else:
        return False
    # Decimal formatting avoids converting a large integer end to a float.
    # Compare the formatted numbers so Decimal trailing zeros and exponent
    # spelling do not hide the same 15 significant digits.
    if isinstance(missed, int):
        missed = Decimal(missed)
    with localcontext() as context:
        context.rounding = ROUND_HALF_EVEN
        missed_text = format(missed, ".15g")
    return Decimal(format(observed, ".15g")) == Decimal(missed_text)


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


def _numbers(
    *values: _Number, scale: int = 1, required: tuple[_Number, ...] = ()
) -> tuple[str, ...]:
    # Scaling keeps the values' order, so texts are checked against the
    # values themselves; the scaled value decides only whether a text may
    # look whole, so a threshold of 0.98 is shown as 98, not as the float's
    # 17-digit expansion.
    places = 2 if scale == 100 else 0
    scaled = tuple(
        _shift_decimal(value, places) if isinstance(value, Decimal) else value * scale
        for value in values
    )
    digits_needed = max((_MIN_DIGITS, *(_significant_digits(end) for end in required)))
    for digits in range(min(digits_needed, _MAX_DIGITS), _MAX_DIGITS + 1):
        for compact in (True, False):
            texts = tuple(
                _number_text(value, digits, compact=compact) for value in scaled
            )
            if _faithful(values, scale, texts, required):
                return texts
    # Float multiplication can lose a digit when making a percentage. Try
    # shifting the original shortest text exactly before expanding every
    # binary digit; the same order and round-trip checks still apply.
    texts = tuple(
        str(_shift_decimal(Decimal(repr(value)), places))
        if isinstance(value, float)
        else str(scaled_value)
        for value, scaled_value in zip(values, scaled, strict=True)
    )
    if _faithful(values, scale, texts, required):
        return texts
    # Distinct values that scaling made equal: exact decimal texts.
    return tuple(_exact(_shift_decimal(Decimal(value), places)) for value in values)


def _shift_decimal(value: Decimal, places: int) -> Decimal:
    # Scaling percentages, or reading them back, must preserve every digit
    # without applying the caller's Decimal context.
    if not places:
        return value
    sign, digits, exponent = value.as_tuple()
    assert isinstance(exponent, int)  # Only finite numbers reach this helper.
    return Decimal((sign, digits, exponent + places))


def _significant_digits(value: _Number) -> int:
    text = repr(value) if isinstance(value, float) else str(value)
    return len(Decimal(text).as_tuple().digits)


def _exact(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _number_text(value: _Number, digits: int, *, compact: bool) -> str:
    if not isinstance(value, float):
        return str(value)
    # Enough digits for the whole part, so 12345.6 is not shown as 1.235e+04.
    whole_digits = len(f"{abs(value):.0f}")
    # A precise bound need not expose another float's binary rounding.
    # Use its actual shortest text: formatting at that digit count can
    # instead produce a neighbouring float.
    if compact and _significant_digits(value) <= max(digits, whole_digits):
        return repr(value).removesuffix(".0")
    return format(value, f".{min(max(digits, whole_digits), _MAX_DIGITS)}g")


def _faithful(
    values: tuple[_Number, ...],
    scale: int,
    texts: tuple[str, ...],
    required: tuple[_Number, ...],
) -> bool:
    exact = [Decimal(value) for value in values]
    displayed = [Decimal(text) for text in texts]
    if not all(text.is_finite() for text in displayed):
        return False
    places = 2 if scale == 100 else 0
    # A shortest float repr can have the same digit count as a different
    # rounded decimal text. Required ends must read back as their own value,
    # including after exactly undoing percent scaling.
    for value, text in zip(
        required, displayed[len(values) - len(required) :], strict=True
    ):
        if isinstance(value, float) and float(_shift_decimal(text, -places)) != value:
            return False
    # Scale the shortest text here: 0.57 means 57%, even when multiplying
    # its float by 100 yields 56.99999999999999. Order is still checked
    # against the exact values below, so distinct shares remain distinct.
    for value, text in zip(values, displayed, strict=True):
        if not _is_whole(_shift_decimal(Decimal(str(value)), places)) and _is_whole(
            text
        ):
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
