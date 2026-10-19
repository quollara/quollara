"""Reference evaluator: the IR's semantics, written as plain Python.

This is the executable specification of the IR. Rows are dicts and ``None``
is null. Where a runtime disagrees with this module, the runtime is wrong.

Numbers compare in a total order: NaN equals NaN and is greater than every
other number.
"""

import math
import re
from typing import Any

from quollara.core import ir

Row = dict[str, Any]


def evaluate(node: ir.Expr, rows: list[Row], index: int) -> Any:
    """Returns the value of a row expression for ``rows[index]``.

    All rows are passed because some expressions, such as duplicate
    detection, depend on rows other than the current one.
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
    raise NotImplementedError(f"no reference semantics for {type(node).__name__}")


def aggregate(node: ir.Agg, rows: list[Row]) -> Any:
    """Returns the value of an aggregation over all rows."""
    indexes = range(len(rows))
    match node:
        case ir.RowCount():
            return len(rows)
        case ir.Count(operand):
            return sum(evaluate(operand, rows, i) is not None for i in indexes)
        case ir.CountWhere(predicate):
            return sum(evaluate(predicate, rows, i) is True for i in indexes)
    raise NotImplementedError(f"no reference semantics for {type(node).__name__}")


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
    """Rewrites $ so it matches only at the end of the string.

    Python's $ also matches before a trailing newline; the IR's does not.
    Escapes and character classes are left as they are.
    """
    out, index, in_class = [], 0, False
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            out.append(pattern[index : index + 2])
            index += 2
            continue
        if in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
        elif char == "$":
            char = "\\Z"
        out.append(char)
        index += 1
    return "".join(out)
