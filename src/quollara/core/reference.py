"""What every expression means, written as plain Python, row by row.

This is the IR's executable definition. Exact operations must agree with
it; a runtime's mean may differ within the accuracy :class:`ir.Mean`
allows. Rows are dicts, with None for a missing value. It is meant for a
few rows, as ``qa.testing.evaluate`` and the conformance tests use it; runs
never do.
"""

from __future__ import annotations

import math
import re
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Any, assert_never

from quollara.core import _patterns, date_formats, ir, parse

type Row = dict[str, Any]
"""One row: column names to plain Python values, with None for missing."""


class RowFailure(ArithmeticError):
    """An expression failed on a row, such as an ``add`` that overflowed.

    Its message is Quollara's own words, such as ``"add result does not fit
    signed Int64"``.
    """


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
        RowFailure: If the expression fails on that row. Every operand is
            evaluated, so a failure passes through ``&`` and ``|``.
        NotImplementedError: If the expression has a node with no reference
            semantics.
    """
    return _value(node, rows, index, ())


def _value(
    node: ir.Expr, rows: list[Row], index: int, elements: tuple[Any, ...]
) -> Any:
    """The value of ``node`` for ``rows[index]``, inside these list elements.

    ``elements`` holds each enclosing list predicate's current element,
    nearest first, as ``ir.Element`` names them by depth.
    """
    match node:
        case ir.Col(name, missing=markers):
            value = rows[index][name]
            return None if markers is not None and _marked(value, markers) else value
        case ir.Lit(value):
            return value
        case ir.Field(operand, name):
            parent = _value(operand, rows, index, elements)
            return None if parent is None else parent.get(name)
        case ir.ListLen(operand):
            value = _value(operand, rows, index, elements)
            return None if value is None else len(value)
        case ir.ListGet(operand, offset):
            value = _value(operand, rows, index, elements)
            if value is None or not -len(value) <= offset < len(value):
                return None
            return value[offset]
        case ir.Element(depth):
            if node.binding is not None or depth >= len(elements):
                raise ValueError("element is outside its list predicate binding")
            return elements[depth]
        case ir.ListAll(operand, predicate) | ir.ListAny(operand, predicate):
            items = _value(operand, rows, index, elements)
            if items is None:
                return None
            results = [
                _value(predicate, rows, index, (item, *elements)) for item in items
            ]
            decisive = not isinstance(node, ir.ListAll)
            if decisive in results:
                return decisive
            return None if None in results else not decisive
        case ir.IsNull(operand):
            value = _value(operand, rows, index, elements)
            return value is None or (node.nan_is_missing and _is_nan(value))
        case ir.Not(operand):
            value = _value(operand, rows, index, elements)
            return None if value is None else not value
        case ir.And(left, right):
            a, b = (
                _value(left, rows, index, elements),
                _value(right, rows, index, elements),
            )
            if a is False or b is False:
                return False
            return None if a is None or b is None else True
        case ir.Or(left, right):
            a, b = (
                _value(left, rows, index, elements),
                _value(right, rows, index, elements),
            )
            if a is True or b is True:
                return True
            return None if a is None or b is None else False
        case ir.Compare(op, left, right):
            return _compare(
                op,
                _value(left, rows, index, elements),
                _value(right, rows, index, elements),
            )
        case ir.Near(left, right):
            a, b = (
                _value(left, rows, index, elements),
                _value(right, rows, index, elements),
            )
            if a is None or b is None:
                return None
            if _compare(ir.CompareOp.EQ, a, b):
                return True
            # Each step in Float64, in the order ir.Near states.
            sizes = 0.0
            for position, part in enumerate(node.rounding):
                size = abs(float(_value(part, rows, index, elements)))
                sizes = size if position == 0 else sizes + size
            if not sizes <= ir.MAX_FLOAT64:
                return False
            difference = abs(float(a) - float(b))
            return difference <= node.tolerance + sizes * node.factor
        case ir.IsIn(operand, values):
            value = _value(operand, rows, index, elements)
            if value is None:
                return None
            return any(_compare(ir.CompareOp.EQ, value, v.value) for v in values)
        case ir.Between(operand, low, high):
            value = _value(operand, rows, index, elements)
            if value is None:
                return None
            return bool(
                _compare(ir.CompareOp.LE, low.value, value)
                and _compare(ir.CompareOp.LE, value, high.value)
            )
        case ir.RegexMatch(operand, pattern):
            value = _value(operand, rows, index, elements)
            if value is None:
                return None
            return re.search(_patterns.for_python(pattern), value) is not None
        case ir.StrLen(operand):
            value = _value(operand, rows, index, elements)
            return None if value is None else len(value)
        case ir.IsValidDate(operand):
            value = _value(operand, rows, index, elements)
            if value is None:
                return None
            return date_formats.is_written_as(value, node.layout)
        case (
            ir.Add(left, right)
            | ir.Sub(left, right)
            | ir.Mul(left, right)
            | ir.Div(left, right)
        ):
            a, b = (
                _value(left, rows, index, elements),
                _value(right, rows, index, elements),
            )
            if a is None or b is None:
                return None
            return _arithmetic(node, a, b)
        case ir.Neg(operand) | ir.Abs(operand):
            a = _value(operand, rows, index, elements)
            if a is None:
                return None
            value = -a if isinstance(node, ir.Neg) else abs(a)
            if isinstance(value, int) and not -(2**63) <= value < 2**63:
                raise RowFailure(f"{_name(node)} result does not fit signed Int64")
            return value
        case ir.Parse(operand, data_type, exact):
            text = _value(operand, rows, index, elements)
            if text is None:
                return None
            try:
                return parse.parse_value(text, data_type, exact=exact)
            except ValueError:
                subject = operand.name if isinstance(operand, ir.Col) else str(operand)
                expected = parse.valid_value(data_type, exact=exact)
                raise RowFailure(f"{subject} is not {expected}") from None
        case ir.CountTrue(predicates):
            # Every predicate is evaluated, so a failure in any passes through.
            results = [_value(p, rows, index, elements) for p in predicates]
            return sum(result is True for result in results)
        case ir.Fails(operands):
            failed = False
            for operand in operands:
                try:
                    _value(operand, rows, index, elements)
                except RowFailure:
                    failed = True
            return failed
        case ir.IsDuplicated(operands):
            key = _key(operands, rows, index)
            if key is None:
                return None
            # Another row whose key fails is the duplicate of none.
            matches = (
                _key(operands, rows, other, failed=None) == key
                for other in range(len(rows))
            )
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
        RowFailure: If its operand fails on a row: a run leaves such rows
            out of a check's aggregations.
        NotImplementedError: If the aggregation has a node with no reference
            semantics, such as :class:`~quollara.core.ir.CountInvalid`, which
            only a run computes.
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
            infinities = {v for v in values if isinstance(v, float) and math.isinf(v)}
            if infinities:
                return math.nan if len(infinities) == 2 else infinities.pop()
            # Preserve the stored integer, decimal, and floating values
            # exactly; converting individual inputs to float loses digits.
            return float(sum(map(Fraction, values)) / len(values))
    raise NotImplementedError(f"no reference semantics for {type(node).__name__}")


_NAN = object()  # every NaN is the same value under the total order


def _marked(value: Any, markers: ir.Markers) -> bool:
    """Whether a value is one of its column's markers, so it is missing."""
    if value is None:
        return False
    if markers.nan and isinstance(value, float) and _is_nan(value):
        return True
    if markers.empty and value == "" and isinstance(value, str):
        return True
    # Text is never equal to a number; the type checker refuses the rest.
    return any(
        isinstance(marker, str) == isinstance(value, str)
        and _compare(ir.CompareOp.EQ, value, marker) is True
        for marker in markers.values
    )


def _is_nan(value: Any) -> bool:
    return isinstance(value, float) and math.isnan(value)


def _non_null(operand: ir.Expr, rows: list[Row]) -> list[Any]:
    values = (evaluate(operand, rows, i) for i in range(len(rows)))
    return [value for value in values if value is not None]


_RAISE = object()


def _key(
    operands: tuple[ir.Expr, ...], rows: list[Row], index: int, *, failed: Any = _RAISE
) -> Any:
    """A row's duplicate key, None if a part is missing; ``failed`` if it fails."""
    values = []
    for operand in operands:
        try:
            values.append(evaluate(operand, rows, index))
        except RowFailure:
            if failed is _RAISE:
                raise
            return failed
    if any(value is None for value in values):
        return None
    return tuple(_NAN if _is_nan(value) else value for value in values)


def rows_where(condition: ir.Expr, rows: list[Row]) -> list[int]:
    """Returns the positions of the rows where a condition is true.

    This is a filter, as ``where=`` applies it: a row where the condition is
    false, null, or fails is left out. A check limited by ``where=`` is
    computed on the rows at these positions, as if the table held only them.

    Args:
        condition: A boolean row expression.
        rows: Every row of the table.

    Returns:
        The positions, in order.
    """
    return [i for i in range(len(rows)) if _true(condition, rows, i)]


def _true(condition: ir.Expr, rows: list[Row], index: int) -> bool:
    try:
        return evaluate(condition, rows, index) is True
    except RowFailure:
        return False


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
        case _:
            assert_never(op)


def _name(node: ir.Expr) -> str:
    return type(node).__name__.lower()


def _arithmetic(node: ir.Expr, a: Any, b: Any) -> Any:
    """One binary operation on two present values, as the IR defines it."""
    name = _name(node)
    if isinstance(node, ir.Div) or isinstance(a, float) or isinstance(b, float):
        # Floats: an integer converts to Float64 exactly, or the row fails.
        for value in (a, b):
            if isinstance(value, int) and abs(value) > 2**53:
                raise RowFailure(f"{name} cannot convert {value} to a float exactly")
        x, y = float(a), float(b)
        if isinstance(node, ir.Div):
            if y == 0:
                raise RowFailure("div by zero")
            return x / y
        return _apply(node, x, y)
    if isinstance(a, Decimal) or isinstance(b, Decimal):
        # Exact independent arithmetic, unaffected by a caller's global
        # Decimal context. Core rejects impossible precision combinations
        # using the input schema before runtime execution, so 80 digits
        # hold every exact result.
        with localcontext() as context:
            context.prec = 80
            return _apply(node, Decimal(a), Decimal(b))
    value = _apply(node, a, b)
    if not -(2**63) <= value < 2**63:
        raise RowFailure(f"{name} result does not fit signed Int64")
    return value


def _apply(node: ir.Expr, a: Any, b: Any) -> Any:
    """Adds, subtracts or multiplies, as the node says."""
    match node:
        case ir.Add():
            return a + b
        case ir.Sub():
            return a - b
        case ir.Mul():
            return a * b
    raise AssertionError(f"not a sum, difference or product: {node}")
