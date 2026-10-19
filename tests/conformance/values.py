"""Comparing computed values with expected ones."""

import math
from typing import Any


def same(actual: Any, expected: Any) -> bool:
    """Equality that treats NaN as equal to NaN and floats as approximate.

    Means are floating-point and may differ in the last digits between
    engines; everything else must match exactly, including its type.
    """
    if isinstance(actual, float) and isinstance(expected, float):
        if math.isnan(actual) or math.isnan(expected):
            return math.isnan(actual) and math.isnan(expected)
        return math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-9)
    return bool(actual == expected) and type(actual) is type(expected)


def same_rows(actual: list[dict[str, Any]], expected: list[dict[str, Any]]) -> bool:
    """Row-by-row equality using :func:`same` for every value."""
    return len(actual) == len(expected) and all(
        a.keys() == e.keys() and all(same(a[k], e[k]) for k in a)
        for a, e in zip(actual, expected, strict=True)
    )
