"""Reference evaluator: the IR's semantics, written as plain Python.

This is the executable specification of the IR. Rows are dicts and ``None``
is null. Where a runtime disagrees with this module, the runtime is wrong.
"""

from typing import Any

from quollara.core import ir

Row = dict[str, Any]


def evaluate(node: ir.Expr, row: Row) -> Any:
    """Returns the value of a row expression for one row."""
    match node:
        case ir.Col(name):
            return row[name]
        case ir.IsNull(operand):
            return evaluate(operand, row) is None
        case ir.Not(operand):
            value = evaluate(operand, row)
            return None if value is None else not value
        case ir.And(left, right):
            a, b = evaluate(left, row), evaluate(right, row)
            if a is False or b is False:
                return False
            return None if a is None or b is None else True
        case ir.Or(left, right):
            a, b = evaluate(left, row), evaluate(right, row)
            if a is True or b is True:
                return True
            return None if a is None or b is None else False
    raise NotImplementedError(f"no reference semantics for {type(node).__name__}")


def aggregate(node: ir.Agg, rows: list[Row]) -> Any:
    """Returns the value of an aggregation over all rows."""
    match node:
        case ir.RowCount():
            return len(rows)
        case ir.Count(operand):
            return sum(evaluate(operand, row) is not None for row in rows)
        case ir.CountWhere(predicate):
            return sum(evaluate(predicate, row) is True for row in rows)
    raise NotImplementedError(f"no reference semantics for {type(node).__name__}")
