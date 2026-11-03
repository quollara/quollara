"""The parts of ``ir.Near`` every SQL runtime writes the same way.

Its sizes are added in one order, with explicit parentheses, so that every
engine computes the same Float64 value, and decides the boundary alike.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from quollara.core import ir


def sizes(
    values: Sequence[str],
    add: Callable[[str, str], str] = lambda a, b: f"({a} + {b})",
) -> str:
    """Returns ``((ABS(v0) + ABS(v1)) + ...) + ABS(vk)``, added left to right.

    Args:
        values: The SQL of ``ir.Near.rounding``'s values, as Float64.
        add: How the engine adds two Float64 values.

    Returns:
        The SQL of the sizes; ``0`` written as a Float64 if there are none.
    """
    total = ""
    for value in values:
        size = f"ABS({value})"
        total = size if not total else add(total, size)
    return total or "0E0"


def double(value: float, cast: str) -> str:
    """Returns a Float64 literal that every engine reads as this exact value.

    Args:
        value: The value; its shortest text reads back as itself.
        cast: The engine's Float64 type, such as ``DOUBLE``.
    """
    return f"CAST({value!r} AS {cast})"


def finite_limit(cast: str) -> str:
    """Returns the largest finite Float64, as a literal of the engine's type."""
    return double(ir.MAX_FLOAT64, cast)
