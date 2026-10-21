"""Reference evaluator: the IR's semantics, written as plain Python.

This is the executable specification of the IR. Rows are dicts and ``None``
is null. Where a runtime disagrees with this module, the runtime is wrong.
The conformance tests compare every runtime with it, and
``quollara.testing`` uses it to show what a declaration means on example
rows.

It is never on the path of a run: it is slow, row by row, and meant for a
few rows at a time. It depends on the IR alone.

Numbers compare in a total order: NaN equals NaN and is greater than every
other number.
"""

from __future__ import annotations

import math
import re
from datetime import date
from decimal import Decimal, localcontext
from typing import Any

from quollara.core import ir

type Row = dict[str, Any]
"""One row: column names to plain Python values, with None for missing."""


def evaluate(node: ir.Expr, rows: list[Row], index: int) -> Any:
    """Returns the value of a row expression for ``rows[index]``.

    All rows are passed because some expressions, such as duplicate
    detection, depend on rows other than the current one.

    Args:
        node: The row expression.
        rows: Every row of the table.
        index: The position of the row to evaluate.

    Returns:
        The expression's value for that row; None where it is null.

    Raises:
        NotImplementedError: If the expression has a node with no reference
            semantics.
    """
    match node:
        case ir.Col(name):
            return rows[index][name]
        case ir.Lit(value):
            return value
        case ir.IsNull(operand):
            return evaluate(operand, rows, index) is None
        case ir.Not(operand):
            value = evaluate(operand, rows, index)
            return None if value is None else not value
        case ir.And(left, right):
            a, b = evaluate(left, rows, index), evaluate(right, rows, index)
            if a is False or b is False:
                return False
            return None if a is None or b is None else True
        case ir.Or(left, right):
            a, b = evaluate(left, rows, index), evaluate(right, rows, index)
            if a is True or b is True:
                return True
            return None if a is None or b is None else False
        case ir.Compare(op, left, right):
            return _compare(
                op, evaluate(left, rows, index), evaluate(right, rows, index)
            )
        case ir.IsIn(operand, values):
            value = evaluate(operand, rows, index)
            if value is None:
                return None
            return any(_compare(ir.CompareOp.EQ, value, v.value) for v in values)
        case ir.Between(operand, low, high):
            value = evaluate(operand, rows, index)
            if value is None:
                return None
            return bool(
                _compare(ir.CompareOp.LE, low.value, value)
                and _compare(ir.CompareOp.LE, value, high.value)
            )
        case ir.RegexMatch(operand, pattern):
            value = evaluate(operand, rows, index)
            if value is None:
                return None
            return re.search(_end_of_string(pattern), value) is not None
        case ir.StrLen(operand):
            value = evaluate(operand, rows, index)
            return None if value is None else len(value)
        case ir.IsValidDate(operand):
            value = evaluate(operand, rows, index)
            if value is None:
                return None
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
                return False
            try:
                date.fromisoformat(value)
            except ValueError:
                return False
            return True
        case ir.Add(left, right):
            a, b = evaluate(left, rows, index), evaluate(right, rows, index)
            if a is None or b is None:
                return None
            if isinstance(a, Decimal) and isinstance(b, Decimal):
                # Exact independent arithmetic, unaffected by a caller's
                # global Decimal context. Core rejects impossible precision
                # combinations using the input schema before runtime execution.
                with localcontext() as context:
                    context.prec = 39
                    return a + b
            value = a + b
            if isinstance(value, int) and not -(2**63) <= value < 2**63:
                raise OverflowError("add result does not fit signed Int64")
            return value
        case ir.CountTrue(predicates):
            return sum(evaluate(p, rows, index) is True for p in predicates)
        case ir.IsDuplicated(operands):
            key = _key(operands, rows, index)
            if key is None:
                return None
            matches = (_key(operands, rows, other) == key for other in range(len(rows)))
            return sum(matches) > 1
    raise NotImplementedError(f"no reference semantics for {type(node).__name__}")


def aggregate(node: ir.Agg, rows: list[Row]) -> Any:
    """Returns the value of an aggregation over all rows.

    Args:
        node: The aggregation.
        rows: Every row of the table.

    Returns:
        The aggregation's value, as a plain Python scalar.

    Raises:
        NotImplementedError: If the aggregation has a node with no reference
            semantics.
    """
    indexes = range(len(rows))
    match node:
        case ir.RowCount():
            return len(rows)
        case ir.Count(operand):
            return sum(evaluate(operand, rows, i) is not None for i in indexes)
        case ir.CountWhere(predicate):
            return sum(evaluate(predicate, rows, i) is True for i in indexes)
        case ir.NUnique(operand):
            values = _non_null(operand, rows)
            return len({_NAN if _is_nan(v) else v for v in values})
        case ir.Minimum(operand):
            return min(_non_null(operand, rows), key=_order, default=None)
        case ir.Maximum(operand):
            return max(_non_null(operand, rows), key=_order, default=None)
        case ir.Mean(operand):
            values = _non_null(operand, rows)
            if not values:
                return None
            if any(_is_nan(v) for v in values):
                return math.nan
            return math.fsum(float(v) for v in values) / len(values)
    raise NotImplementedError(f"no reference semantics for {type(node).__name__}")


_NAN = object()  # every NaN is the same value under the total order


def _is_nan(value: Any) -> bool:
    return isinstance(value, float) and math.isnan(value)


def _non_null(operand: ir.Expr, rows: list[Row]) -> list[Any]:
    values = (evaluate(operand, rows, i) for i in range(len(rows)))
    return [value for value in values if value is not None]


def _key(operands: tuple[ir.Expr, ...], rows: list[Row], index: int) -> Any:
    values = tuple(evaluate(operand, rows, index) for operand in operands)
    if any(value is None for value in values):
        return None
    return tuple(_NAN if _is_nan(value) else value for value in values)


def rows_where(condition: ir.Expr, rows: list[Row]) -> list[int]:
    """Returns the positions of the rows where a condition is true.

    This is a filter, as ``where=`` applies it: a row where the condition is
    false or null is left out. A check limited by ``where=`` is computed on
    the rows at these positions, as if the table held only them.

    Args:
        condition: A boolean row expression.
        rows: Every row of the table.

    Returns:
        The positions, in order.
    """
    return [i for i in range(len(rows)) if evaluate(condition, rows, i) is True]


def failing_positions(
    condition: ir.Expr, rows: list[Row], limit: int | None
) -> list[int]:
    """Returns the positions of the rows where ``condition`` is true.

    A null condition does not make a row fail.

    Args:
        condition: A rule's failing-row condition.
        rows: Every row of the table.
        limit: The most positions to return, the first ones; None for all.

    Returns:
        The positions, in order.
    """
    positions = rows_where(condition, rows)
    return positions if limit is None else positions[:limit]


def _order(value: Any) -> tuple[int, Any]:
    """Sort key for the total order: NaN after every other number."""
    if isinstance(value, float) and math.isnan(value):
        return (1, 0)
    return (0, value)


def _compare(op: ir.CompareOp, a: Any, b: Any) -> bool | None:
    if a is None or b is None:
        return None
    x, y = _order(a), _order(b)
    match op:
        case ir.CompareOp.EQ:
            return x == y
        case ir.CompareOp.NE:
            return x != y
        case ir.CompareOp.LT:
            return x < y
        case ir.CompareOp.LE:
            return x <= y
        case ir.CompareOp.GT:
            return x > y
        case ir.CompareOp.GE:
            return x >= y


def _end_of_string(pattern: str) -> str:
    """Rewrites $ outside multiline mode to match only the end of the string.

    Python's $ also matches before a trailing newline; the IR's does not.
    In multiline mode both match at newlines. Scoped flags, escapes, character
    classes, and verbose comments retain their meaning.
    """
    out, index, in_class = [], 0, False
    multiline, verbose = False, False
    groups: list[tuple[bool, bool]] = []
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            out.append(pattern[index : index + 2])
            index += 2
            continue
        if in_class:
            in_class = char != "]"
        elif verbose and char == "#":
            end = pattern.find("\n", index)
            if end == -1:
                end = len(pattern)
            out.append(pattern[index:end])
            index = end
            continue
        elif char == "[":
            in_class = True
            end = index + 1
            end += pattern.startswith("^", end)
            end += pattern.startswith("]", end)
            out.append(pattern[index:end])
            index = end
            continue
        elif flags := re.match(r"\(\?([msx]*)(?:-([msx]+))?([:)])", pattern[index:]):
            enabled, disabled, closing = flags.groups()
            if closing == ":":
                groups.append((multiline, verbose))
            multiline = (multiline or "m" in enabled) and "m" not in (disabled or "")
            verbose = (verbose or "x" in enabled) and "x" not in (disabled or "")
            out.append(flags.group())
            index += len(flags.group())
            continue
        elif char == "(":
            groups.append((multiline, verbose))
        elif char == ")" and groups:
            multiline, verbose = groups.pop()
        elif char == "$" and not multiline:
            char = "\\Z"
        out.append(char)
        index += 1
    return "".join(out)
