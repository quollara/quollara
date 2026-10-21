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

    Simple conditions are a column compared with a value or another column,
    one of a set of values, between two values, matching a pattern, missing
    or present, and these joined with ``&`` and ``|``.

    Example::

        in_words(col("status").eq("paid"))          # "status is 'paid'"
        in_words(col("amount").gt(0) & col("ts").is_not_null())
        # "amount > 0 and ts is present"
        in_words(col("sku").str_len().eq(8))       # "col('sku').str_len().eq(8)"

    Args:
        condition: A boolean IR expression.
    """
    match condition:
        case ir.Compare(op, ir.Col(name), ir.Lit(value)):
            return f"{name} {_COMPARED_WITH_A_VALUE[op]} {written(value)}"
        case ir.Compare(op, ir.Col(left), ir.Col(right)):
            return f"{left} {_COMPARED_WITH_A_COLUMN[op]} {right}"
        case ir.IsIn(ir.Col(name), values):
            listed = ", ".join(written(value.value) for value in values)
            return f"{name} is one of {listed}"
        case ir.Between(ir.Col(name), ir.Lit(low), ir.Lit(high)):
            return f"{name} is between {written(low)} and {written(high)}"
        case ir.RegexMatch(ir.Col(name), pattern):
            return f"{name} matches {written(pattern)}"
        case ir.IsValidDate(ir.Col(name), format):
            return f"{name} is a valid calendar date in {written(format)} format"
        case ir.IsNull(ir.Col(name)):
            return f"{name} is missing"
        case ir.Not(ir.IsNull(ir.Col(name))):
            return f"{name} is present"
        case ir.And(left, right):
            return f"{_joined(left, ir.Or)} and {_joined(right, ir.Or)}"
        case ir.Or(left, right):
            return f"{_joined(left, ir.And)} or {_joined(right, ir.And)}"
    return str(condition)


def definition(rule: Rule) -> str:
    """Returns a rule's statement, with the rows it is limited to.

    This is the rule's ``describe()``, followed by its ``where=`` condition
    in words, such as ``"amount > 0, where status is 'paid'"``. Results keep
    it as the check's definition.

    Args:
        rule: The rule to state.

    Returns:
        The statement.
    """
    statement = rule.describe()
    if rule.where is None:
        return statement
    return f"{statement}, where {in_words(rule.where)}"


def _joined(operand: ir.Expr, other: type[ir.And | ir.Or]) -> str:
    # "a and (b or c)": the other connective is parenthesized, so the words
    # group as the condition does.
    text = in_words(operand)
    return f"({text})" if isinstance(operand, other) else text
