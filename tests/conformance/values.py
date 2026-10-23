"""Comparing computed values with expected ones."""

import math
from collections.abc import Iterable
from decimal import Decimal
from fractions import Fraction
from typing import Any


def same(actual: Any, expected: Any) -> bool:
    """Exact, type-sensitive equality, treating NaN as equal to NaN."""
    if (
        isinstance(actual, float)
        and isinstance(expected, float)
        and (math.isnan(actual) or math.isnan(expected))
    ):
        return math.isnan(actual) and math.isnan(expected)
    return bool(actual == expected) and type(actual) is type(expected)


def within_mean_accuracy(
    actual: Any, values: Iterable[int | float | Decimal | None]
) -> bool:
    """Checks a mean against the IR's accuracy, independently of evaluators.

    Args:
        actual: The runtime's aggregate value.
        values: Stored or computed operand values, before aggregation.

    Returns:
        Whether the mean has the right type and special-value behavior,
        or differs from the once-rounded exact mean by at most
        ``(n + 4) * 2**-53 * mean(abs(values)) + n * 2**-1074``.
        Rational arithmetic keeps both the bound and error from overflowing
        or underflowing while testing extreme finite values.
    """
    present = [value for value in values if value is not None]
    if not present:
        return actual is None
    if type(actual) is not float:
        return False
    if any(math.isnan(value) for value in present):
        return math.isnan(actual)
    positive_infinity = any(value == math.inf for value in present)
    negative_infinity = any(value == -math.inf for value in present)
    if positive_infinity and negative_infinity:
        return math.isnan(actual)
    if positive_infinity or negative_infinity:
        return actual == (math.inf if positive_infinity else -math.inf)
    if not math.isfinite(actual):
        return False
    exact_values = [Fraction(value) for value in present]
    count = len(exact_values)
    center = Fraction(float(sum(exact_values, Fraction()) / count))
    magnitudes = sum(map(abs, exact_values), Fraction()) / count
    bound = (count + 4) * Fraction(1, 2**53) * magnitudes
    bound += count * Fraction(1, 2**1074)
    return abs(Fraction(actual) - center) <= bound


def same_rows(actual: list[dict[str, Any]], expected: list[dict[str, Any]]) -> bool:
    """Row-by-row equality using :func:`same` for every value."""
    return len(actual) == len(expected) and all(
        a.keys() == e.keys() and all(same(a[k], e[k]) for k in a)
        for a, e in zip(actual, expected, strict=True)
    )
