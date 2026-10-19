"""Translation of IR nodes into Polars expressions.

Each supported node type registers one translation. Whether the runtime
supports a node type is derived from these registrations, so the two cannot
drift apart. Translation assumes the metric has passed the core type rules.
"""

from __future__ import annotations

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
def _(node: ir.RowCount) -> pl.Expr:
    return pl.len()


@to_polars.register
def _(node: ir.Count) -> pl.Expr:
    return to_polars(node.operand).count()


@to_polars.register
def _(node: ir.CountWhere) -> pl.Expr:
    # Summing booleans counts true values; nulls are skipped, as the IR requires.
    return _boolean(node.predicate).sum()
