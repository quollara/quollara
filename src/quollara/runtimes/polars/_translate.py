"""Translation of IR nodes into Polars expressions.

Each supported node type registers one translation. Whether the runtime
supports a node type is derived from these registrations, so the two cannot
drift apart. Translation assumes the metric has passed the core type rules.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from functools import singledispatch

import polars as pl

from quollara.core import ir
from quollara.core.errors import QuollaraError


class UnsupportedNodeError(QuollaraError):
    """An IR node has no Polars translation."""


@singledispatch
def to_polars(node: ir.Node) -> pl.Expr:
    """Translates an IR node into an equivalent Polars expression.

    Args:
        node: The node to translate, with all of its descendants.

    Returns:
        The Polars expression.

    Raises:
        UnsupportedNodeError: If a node in the tree has no translation.
    """
    raise UnsupportedNodeError(
        f"polars runtime does not support IR node {type(node).__name__!r}"
    )


def can_translate(node_type: type[ir.Node]) -> bool:
    """Reports whether a translation is registered for ``node_type``."""
    return to_polars.dispatch(node_type) is not to_polars.dispatch(ir.Node)


@to_polars.register
def _(node: ir.Col) -> pl.Expr:
    return pl.col(node.name)


@to_polars.register
def _(node: ir.IsNull) -> pl.Expr:
    return to_polars(node.operand).is_null()


def to_predicate(node: ir.Expr) -> pl.Expr:
    """Translates a type-checked condition into a Polars boolean expression.

    Args:
        node: A condition that passed ``typecheck.check_predicate``.

    Returns:
        A Boolean expression, true where the condition holds.
    """
    return _boolean(node)


def _boolean(node: ir.Expr) -> pl.Expr:
    # The core type rules only let boolean or untyped (null) operands reach a
    # boolean position, so this cast never turns a number into a boolean. It
    # turns untyped nulls into boolean nulls, which Polars' ~, & and | accept.
    return to_polars(node).cast(pl.Boolean)


@to_polars.register
def _(node: ir.Not) -> pl.Expr:
    return ~_boolean(node.operand)


@to_polars.register
def _(node: ir.And) -> pl.Expr:
    return _boolean(node.left) & _boolean(node.right)


@to_polars.register
def _(node: ir.Or) -> pl.Expr:
    return _boolean(node.left) | _boolean(node.right)


@to_polars.register
def _(node: ir.Lit) -> pl.Expr:
    value = node.value
    if isinstance(value, datetime) and value.utcoffset() is not None:
        # Columns with a time zone are converted to UTC when loaded.
        value = value.astimezone(UTC)
    return pl.lit(value)


# Polars' comparisons return null for null operands and order NaN as the
# largest number, as the IR specifies.
_COMPARISONS: dict[ir.CompareOp, Callable[[pl.Expr, pl.Expr], pl.Expr]] = {
    ir.CompareOp.EQ: pl.Expr.eq,
    ir.CompareOp.NE: pl.Expr.ne,
    ir.CompareOp.LT: pl.Expr.lt,
    ir.CompareOp.LE: pl.Expr.le,
    ir.CompareOp.GT: pl.Expr.gt,
    ir.CompareOp.GE: pl.Expr.ge,
}


@to_polars.register
def _(node: ir.Compare) -> pl.Expr:
    return _COMPARISONS[node.op](to_polars(node.left), to_polars(node.right))


@to_polars.register
def _(node: ir.IsIn) -> pl.Expr:
    operand = to_polars(node.operand)
    if not node.values:
        return pl.when(operand.is_null()).then(None).otherwise(pl.lit(False))
    # An OR of equality comparisons rather than Polars' is_in, which requires
    # the values to match the column's type exactly (an integer column
    # checked against [1.0, 3] fails). any_horizontal uses Kleene logic.
    return pl.any_horizontal([operand.eq(to_polars(value)) for value in node.values])


@to_polars.register
def _(node: ir.Between) -> pl.Expr:
    low, high = to_polars(node.low), to_polars(node.high)
    return to_polars(node.operand).is_between(low, high, closed="both")


def _string(node: ir.Expr) -> pl.Expr:
    # The core type rules only let string or untyped (null) operands reach a
    # string position. The cast turns dictionary-encoded strings (Polars
    # Categorical) and untyped nulls into String, which str functions need.
    return to_polars(node).cast(pl.String)


@to_polars.register
def _(node: ir.RegexMatch) -> pl.Expr:
    return _string(node.operand).str.contains(node.pattern)


@to_polars.register
def _(node: ir.StrLen) -> pl.Expr:
    return _string(node.operand).str.len_chars()


@to_polars.register
def _(node: ir.IsDuplicated) -> pl.Expr:
    keys = [
        to_polars(operand).alias(f"k{i}") for i, operand in enumerate(node.operands)
    ]
    # Polars counts two nulls as duplicates of each other; the IR says a row
    # with a null key is never a duplicate, so those rows become null.
    any_null = pl.any_horizontal([key.is_null() for key in keys])
    duplicated = pl.struct(keys).is_duplicated()
    return pl.when(any_null).then(pl.lit(None, dtype=pl.Boolean)).otherwise(duplicated)


@to_polars.register
def _(node: ir.RowCount) -> pl.Expr:
    return pl.len()


@to_polars.register
def _(node: ir.Count) -> pl.Expr:
    return to_polars(node.operand).count()


@to_polars.register
def _(node: ir.CountWhere) -> pl.Expr:
    # Summing booleans counts true values; nulls are skipped, as the IR requires.
    return _boolean(node.predicate).sum()


@to_polars.register
def _(node: ir.NUnique) -> pl.Expr:
    # Polars' n_unique counts null as a value; the IR counts non-null values.
    return to_polars(node.operand).drop_nulls().n_unique()


@to_polars.register
def _(node: ir.Minimum) -> pl.Expr:
    # Polars' min skips NaN unless every value is NaN, which matches the total
    # order: NaN is the largest number.
    return to_polars(node.operand).min()


@to_polars.register
def _(node: ir.Maximum) -> pl.Expr:
    # Polars' max skips NaN; under the total order NaN is the largest number,
    # so nan_max, which returns NaN when one is present, is used instead.
    return to_polars(node.operand).nan_max()


@to_polars.register
def _(node: ir.Mean) -> pl.Expr:
    return to_polars(node.operand).mean()
