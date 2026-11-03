"""How declarations are written in words, for descriptions and reports.

Values appear as the user wrote them, and simple conditions as plain words.
Anything else is shown as the builder code that creates it, so a
description never says less than the declaration does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from quollara.core import ir

if TYPE_CHECKING:
    from quollara.core.rule import Rule

_COMPARED_WITH_A_VALUE = {
    ir.CompareOp.EQ: "is",
    ir.CompareOp.NE: "is not",
    ir.CompareOp.LT: "<",
    ir.CompareOp.LE: "≤",
    ir.CompareOp.GT: ">",
    ir.CompareOp.GE: "≥",
}
_COMPARED_WITH_A_COLUMN = {
    **_COMPARED_WITH_A_VALUE,
    ir.CompareOp.EQ: "=",
    ir.CompareOp.NE: "≠",
}
# A value compared with a column reads as the column compared with the value.
_TURNED_ROUND = {
    ir.CompareOp.EQ: ir.CompareOp.EQ,
    ir.CompareOp.NE: ir.CompareOp.NE,
    ir.CompareOp.LT: ir.CompareOp.GT,
    ir.CompareOp.LE: ir.CompareOp.GE,
    ir.CompareOp.GT: ir.CompareOp.LT,
    ir.CompareOp.GE: ir.CompareOp.LE,
}


def written(value: object) -> str:
    r"""Returns a value as a description shows it: as the user wrote it.

    Text is quoted but never escaped, so a pattern such as ``^[0-9]{3}$`` reads
    exactly as it was given, and can be copied back. Other values appear as
    they print: ``2026-01-01``, ``12.50``, ``True``.

    Args:
        value: A pattern, an allowed value, or a bound.

    Returns:
        Text in single quotes (double quotes if it contains a single quote),
        or any other value's string form.
    """
    if isinstance(value, str):
        quote = '"' if "'" in value and '"' not in value else "'"
        return f"{quote}{value}{quote}"
    return str(value)


def in_words(condition: ir.Expr) -> str:
    """Returns a condition in words, or as builder code if it is not simple.

    Simple conditions are a column compared with a value, either way round,
    or with another column, one of a set of values, between two values,
    within a tolerance of a value or another column, matching a pattern,
    missing or present, and these joined with ``&`` and ``|``. Where a number
    is compared, columns added together read as a column does:
    ``subtotal + tax``.

    Example::

        in_words(col("status").eq("paid"))          # "status is 'paid'"
        in_words(lit(5).lt(col("quantity")))        # "quantity > 5"
        in_words(col("amount").gt(0) & col("ts").is_not_null())
        # "amount > 0 and ts is present"
        in_words((col("subtotal") + col("tax")).near(col("total"), within=0.005))
        # "subtotal + tax is within 0.005 of total"
        in_words(col("sku").str_len().eq(8))       # "col('sku').str_len().eq(8)"

    Args:
        condition: A boolean IR expression.
    """
    match condition:
        case ir.Compare(op, left, right):
            term = _sum(left)
            if term is not None and isinstance(right, ir.Lit):
                return f"{term} {_COMPARED_WITH_A_VALUE[op]} {written(right.value)}"
            other = _sum(right)
            if term is not None and other is not None:
                return f"{term} {_COMPARED_WITH_A_COLUMN[op]} {other}"
            if other is not None and isinstance(left, ir.Lit):
                turned = _COMPARED_WITH_A_VALUE[_TURNED_ROUND[op]]
                return f"{other} {turned} {written(left.value)}"
        case ir.IsIn(operand, values) if (term := _sum(operand)) is not None:
            listed = ", ".join(written(value.value) for value in values)
            return f"{term} is one of {listed}"
        case ir.Between(operand, ir.Lit(low), ir.Lit(high)) if (
            term := _sum(operand)
        ) is not None:
            return f"{term} is between {written(low)} and {written(high)}"
        case ir.RegexMatch(ir.Col(name), pattern):
            return f"{name} matches {written(pattern)}"
        case ir.IsValidDate(ir.Col(name)):
            return f"{name} is a date written {condition.layout.written}"
        case ir.IsNull(ir.Col(name)):
            return f"{name} is missing"
        case ir.Not(ir.IsNull(ir.Col(name))):
            return f"{name} is present"
        case ir.Near(left, right, within):
            term = _sum(left)
            other = written(right.value) if isinstance(right, ir.Lit) else _sum(right)
            if term is not None and other is not None:
                if within is None:
                    return f"{term} = {other}, up to float rounding"
                return f"{term} is within {written(within)} of {other}"
        case ir.And(left, right):
            return f"{_joined(left, ir.Or)} and {_joined(right, ir.Or)}"
        case ir.Or(left, right):
            return f"{_joined(left, ir.And)} or {_joined(right, ir.And)}"
    return str(condition)


def statement(rule: Rule) -> str:
    """Returns a rule's statement, with the rows it is limited to.

    This is the rule's ``describe()``, followed by its ``where=`` condition
    in words, such as ``"amount > 0, where status is 'paid'"``. Results keep
    it as the check's statement.

    Args:
        rule: The rule to state.

    Returns:
        The statement.
    """
    statement = rule.describe()
    if rule.where is None:
        return statement
    return f"{statement}, where {in_words(rule.where)}"


def _sum(operand: ir.Expr) -> str | None:
    # A column, or columns added together, such as "subtotal + tax".
    match operand:
        case ir.Col(name):
            return name
        case ir.Add(left, right):
            first, second = _sum(left), _sum(right)
            if first is not None and second is not None:
                return f"{first} + {second}"
    return None


def _joined(operand: ir.Expr, other: type[ir.And | ir.Or]) -> str:
    # "a and (b or c)": the other connective is parenthesized, so the words
    # group as the condition does.
    text = in_words(operand)
    return f"({text})" if isinstance(operand, other) else text
