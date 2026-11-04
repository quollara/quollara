"""The parts of IR arithmetic every SQL runtime writes the same way.

Each SQL runtime computes the result in its own dialect. These are the row
failures the IR defines that do not depend on the dialect: an integer
converted to Float64 whose magnitude exceeds ``2**53``, and a zero divisor.
Each is guarded so that it is never null, as an error flag must be.
"""

from __future__ import annotations

from collections.abc import Sequence

from quollara.core import ir, typecheck

EXACT_FLOAT = 2**53
"""The largest integer magnitude that converts to Float64 exactly, as the IR allows."""


def failures(
    node: ir.Expr,
    types: typecheck.Arithmetic,
    texts: Sequence[str],
    double: str,
) -> list[str]:
    """Returns the conditions, each never null, under which the operation fails.

    Overflow of an integer result is the dialect's to write; this covers the
    conversion of integers to Float64 and division by zero.

    Args:
        node: The arithmetic node.
        types: Its exact types, from :func:`quollara.core.typecheck.arithmetic`.
        texts: The SQL of its operands, in order.
        double: The dialect's Float64 type, such as ``DOUBLE``.

    Returns:
        SQL boolean conditions; none if the operation cannot fail this way.
    """
    # Only where every operand is present: a missing one gives a missing
    # result, never a failure.
    present = " AND ".join(f"{text} IS NOT NULL" for text in texts)
    parts = [
        f"({present} AND ({text} > {EXACT_FLOAT} OR {text} < -{EXACT_FLOAT}))"
        for text, exact in zip(texts, types.exact_float, strict=True)
        if exact
    ]
    if isinstance(node, ir.Div):
        parts.append(f"({present} AND CAST({texts[1]} AS {double}) = 0)")
    return parts


def joined(parts: Sequence[str]) -> str:
    """Joins never-null conditions with OR; ``FALSE`` for none."""
    return " OR ".join(parts) if parts else "FALSE"
