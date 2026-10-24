"""Translation of IR nodes into Polars expressions, one per node type.

The runtime supports exactly the node types registered here. Translations
assume the core type rules have passed.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import replace
from datetime import UTC, datetime
from functools import singledispatch
from typing import cast

import polars as pl
import pyarrow as pa

from quollara.core import arrow, ir, typecheck
from quollara.core.errors import QuollaraError
from quollara.core.sql import unused_identifier


class UnsupportedNodeError(QuollaraError):
    """An IR node has no Polars translation."""


@singledispatch
def to_polars(node: ir.Node, schema: pa.Schema) -> pl.Expr:
    """Translates an IR node into an equivalent Polars expression.

    Args:
        node: The node to translate, with all of its descendants.
        schema: The source schema, for exact arithmetic type resolution.

    Returns:
        The Polars expression.

    Raises:
        UnsupportedNodeError: If a node in the tree has no translation.
    """
    raise UnsupportedNodeError(
        f"polars runtime does not support IR node {type(node).__name__!r}"
    )


@to_polars.register
def _(node: ir.Col, schema: pa.Schema) -> pl.Expr:
    return pl.col(node.name)


@to_polars.register
def _(node: ir.Field, schema: pa.Schema) -> pl.Expr:
    expression = to_polars(node.operand, schema).struct.field(node.name)
    return _navigation_value(node, expression, schema)


@to_polars.register
def _(node: ir.ListGet, schema: pa.Schema) -> pl.Expr:
    value = to_polars(node.operand, schema)
    if pa.types.is_fixed_size_list(
        arrow.value_type(typecheck.access_field(node.operand, schema).type)
    ):
        value = value.arr.to_list()
    offset: int | pl.Expr = node.index
    if node.index < 0:
        # Normalize negatives ourselves: Polars' native absolute-value path
        # panics on Int64 minimum. Invalid normalized offsets use a safe,
        # out-of-range positive index and still produce null.
        normalized = value.list.len().cast(pl.Int64) + node.index
        offset = pl.when(normalized.ge(0)).then(normalized).otherwise(2**63 - 1)
    expression = value.list.get(offset, null_on_oob=True)
    return _navigation_value(node, expression, schema)


def _navigation_value(node: ir.Expr, expression: pl.Expr, schema: pa.Schema) -> pl.Expr:
    dtype = arrow.value_type(typecheck.access_field(node, schema).type)
    if pa.types.is_timestamp(dtype) and dtype.tz is not None:
        return expression.dt.convert_time_zone("UTC")
    return expression


@to_polars.register
def _(node: ir.ListLen, schema: pa.Schema) -> pl.Expr:
    value = to_polars(node.operand, schema)
    dtype = arrow.value_type(typecheck.access_field(node.operand, schema).type)
    if pa.types.is_fixed_size_list(dtype):
        value = value.arr.to_list()
    return value.list.len().cast(pl.Int64)


_elements: ContextVar[tuple[pl.Expr, ...]] = ContextVar("polars_elements", default=())


@to_polars.register
def _(node: ir.Element, schema: pa.Schema) -> pl.Expr:
    if node.binding is not None or node.depth >= len(_elements.get()):
        raise UnsupportedNodeError("element is outside its list predicate binding")
    return _navigation_value(node, _elements.get()[node.depth], schema)


@to_polars.register
def _(node: ir.ListAll | ir.ListAny, schema: pa.Schema) -> pl.Expr:
    operand = to_polars(node.operand, schema)
    field = typecheck.list_element(node.operand, schema)
    dtype = arrow.value_type(typecheck.access_field(node.operand, schema).type)
    if pa.types.is_fixed_size_list(dtype):
        operand = operand.arr.to_list()
    descendants = tuple(ir.walk(node.predicate))
    # list.eval cannot resolve named outer columns. Correlated and nested
    # bodies use a vectorized explode/group path rather than per-row Python.
    simple = (
        any(isinstance(child, ir.Element) for child in descendants)
        and not any(
            isinstance(child, (ir.Col, ir.ListAll, ir.ListAny)) for child in descendants
        )
        and all(
            not isinstance(child, ir.Element) or child.depth == 0
            for child in descendants
        )
    )
    if simple:
        token = _elements.set((pl.element(), *_elements.get()))
        try:
            with typecheck.element_scope(field):
                body = _boolean(node.predicate, schema)
        finally:
            _elements.reset(token)
        evaluated = operand.list.eval(body)
        return (
            evaluated.list.all(ignore_nulls=False)
            if isinstance(node, ir.ListAll)
            else evaluated.list.any(ignore_nulls=False)
        )

    outer = _elements.get()
    names = list(schema.names)

    def name(stem: str) -> str:
        unique = unused_identifier(stem, names)
        names.append(unique)
        return unique

    array_name, item_name, row_name = name("_array"), name("_item"), name("_row")
    result_name, length_name = name("_result"), name("_length")
    captures: dict[ir.Expr, tuple[str, pl.Expr, pa.Field[pa.DataType]]] = {}

    def capture(child: ir.Node, depth: int = 0) -> ir.Node:
        root = child
        while isinstance(root, (ir.Field, ir.ListGet)):
            root = root.operand
        if isinstance(root, ir.Col) or (
            isinstance(root, ir.Element) and root.depth > depth
        ):
            # This path belongs to a parent row or an enclosing element.
            # Evaluate just its selected leaf once per parent, before explode;
            # capturing an entire struct can duplicate its unused inner lists.
            def shift(value: ir.Node) -> ir.Node:
                if isinstance(value, ir.Element):
                    return replace(value, depth=value.depth - depth - 1)
                return ir.rebuild(value, shift)

            selected = cast(ir.Expr, shift(child))
            if selected not in captures:
                alias = name("_capture")
                captures[selected] = (
                    alias,
                    to_polars(selected, schema),
                    typecheck.access_field(selected, schema).with_name(alias),
                )
            return ir.col(captures[selected][0])
        if isinstance(child, (ir.ListAll, ir.ListAny)):
            return replace(
                child,
                operand=cast(ir.Expr, capture(child.operand, depth)),
                predicate=cast(ir.Expr, capture(child.predicate, depth + 1)),
            )
        return ir.rebuild(child, lambda value: capture(value, depth))

    rewritten = cast(ir.Expr, capture(node.predicate))
    columns = tuple(value[0] for value in captures.values())
    body_schema = pa.schema([*schema, *(value[2] for value in captures.values())])
    token = _elements.set((pl.col(item_name), *outer))
    try:
        with typecheck.element_scope(field):
            body = _row_expression(rewritten, body_schema).cast(pl.Boolean)
    finally:
        _elements.reset(token)
    identity = isinstance(node, ir.ListAll)

    def evaluate_batch(series: Sequence[pl.Series]) -> pl.Series:
        frame = pl.DataFrame(dict(zip((array_name, *columns), series, strict=True)))
        parents = frame.with_row_index(row_name).with_columns(
            pl.col(array_name).list.len().alias(length_name)
        )
        # Keep only the element and the columns its body needs. Carrying
        # the original list through explode duplicates it per element and
        # turns a linear traversal into quadratic intermediate storage.
        elements = (
            parents.filter(pl.col(length_name) > 0)
            .select(
                pl.col(row_name),
                *(pl.col(n) for n in columns),
                pl.col(array_name).alias(item_name),
            )
            .explode(item_name)
        )
        # Empty and missing arrays have no actual elements: do not evaluate
        # even constant checked arithmetic on their placeholder explode rows.
        if elements.height:
            evaluated = elements.with_columns(body.alias(result_name))
            predicate = pl.col(result_name)
            reduction = (
                predicate.all(ignore_nulls=False)
                if identity
                else predicate.any(ignore_nulls=False)
            )
            reduced = evaluated.group_by(row_name).agg(reduction)
            parents = parents.join(
                reduced, on=row_name, how="left", maintain_order="left"
            )
        else:
            parents = parents.with_columns(
                pl.lit(None, dtype=pl.Boolean).alias(result_name)
            )
        return parents.select(
            pl.when(pl.col(length_name).is_null())
            .then(None)
            .when(pl.col(length_name) == 0)
            .then(identity)
            .otherwise(pl.col(result_name))
            .alias(result_name)
        ).to_series()

    return pl.map_batches(
        [operand, *(value[1] for value in captures.values())],
        evaluate_batch,
        return_dtype=pl.Boolean,
        is_elementwise=True,
    )


@to_polars.register
def _(node: ir.IsNull, schema: pa.Schema) -> pl.Expr:
    return to_polars(node.operand, schema).is_null()


def to_predicate(node: ir.Expr, schema: pa.Schema) -> pl.Expr:
    """Translates a type-checked condition into a Polars boolean expression.

    Args:
        node: A condition that passed ``typecheck.check_predicate``.
        schema: The source schema.

    Returns:
        A Boolean expression, true where the condition holds.
    """
    return _row_expression(node, schema).cast(pl.Boolean)


def _is_scalar(node: ir.Expr) -> bool:
    # Most operators preserve scalar operands. Duplicate detection depends on
    # row cardinality even with constant keys, and Add deliberately computes
    # once per row so checked arithmetic never executes on an empty input.
    return not any(
        isinstance(
            n, (ir.Col, ir.Element, ir.ListAll, ir.ListAny, ir.IsDuplicated, ir.Add)
        )
        for n in ir.walk(node)
    )


def _row_expression(node: ir.Expr, schema: pa.Schema) -> pl.Expr:
    """Broadcasts only a wholly scalar expression to the table's row count."""
    expr = to_polars(node, schema)
    return pl.repeat(expr, pl.len()) if _is_scalar(node) else expr


def _boolean(node: ir.Expr, schema: pa.Schema) -> pl.Expr:
    # The core type rules only let boolean or untyped (null) operands reach a
    # boolean position, so this cast never turns a number into a boolean. It
    # turns untyped nulls into boolean nulls, which Polars' ~, & and | accept.
    return to_polars(node, schema).cast(pl.Boolean)


@to_polars.register
def _(node: ir.Not, schema: pa.Schema) -> pl.Expr:
    return ~_boolean(node.operand, schema)


@to_polars.register
def _(node: ir.And, schema: pa.Schema) -> pl.Expr:
    return _boolean(node.left, schema) & _boolean(node.right, schema)


@to_polars.register
def _(node: ir.Or, schema: pa.Schema) -> pl.Expr:
    return _boolean(node.left, schema) | _boolean(node.right, schema)


@to_polars.register
def _(node: ir.Lit, schema: pa.Schema) -> pl.Expr:
    value = node.value
    if isinstance(value, datetime) and value.utcoffset() is not None:
        # Columns with a time zone are converted to UTC when loaded.
        value = value.astimezone(UTC)
    # Beside a column, Polars broadcasts this scalar without allocating an
    # array for each literal. _row_expression handles wholly constant trees
    # at aggregation/predicate boundaries, where cardinality matters.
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
def _(node: ir.Compare, schema: pa.Schema) -> pl.Expr:
    return _COMPARISONS[node.op](
        _comparison_operand(node.left, schema), _comparison_operand(node.right, schema)
    )


@to_polars.register
def _(node: ir.Near, schema: pa.Schema) -> pl.Expr:
    left = to_polars(node.left, schema).cast(pl.Float64)
    right = to_polars(node.right, schema).cast(pl.Float64)
    return left.eq(right) | (left - right).abs().le(float(node.within))


def _comparison_operand(node: ir.Expr, schema: pa.Schema) -> pl.Expr:
    """Translates a comparison's operand, widening a column so its literal is kept."""
    # Polars converts a literal to the column's type: it rounds a float to
    # Float32, and truncates a time to the column's seconds or milliseconds.
    # Widening to Float64 or to microseconds is exact, and holds every
    # Python literal of that family.
    expression = to_polars(node, schema)
    if isinstance(node, (ir.Col, ir.Field, ir.ListGet, ir.Element)):
        dtype = arrow.value_type(typecheck.access_field(node, schema).type)
        if pa.types.is_float32(dtype):
            # Add already returns Float64.
            return expression.cast(pl.Float64)
        if (pa.types.is_timestamp(dtype) or pa.types.is_duration(dtype)) and (
            dtype.unit in ("s", "ms")
        ):
            return expression.dt.cast_time_unit("us")
    return expression


@to_polars.register
def _(node: ir.IsIn, schema: pa.Schema) -> pl.Expr:
    operand = _comparison_operand(node.operand, schema)
    if not node.values:
        return pl.when(operand.is_null()).then(None).otherwise(pl.lit(False))
    # An OR of equality comparisons keeps the same exact comparison semantics
    # without requiring list values to share the column's storage type.
    # any_horizontal uses Kleene logic.
    return pl.any_horizontal(
        [operand.eq(to_polars(value, schema)) for value in node.values]
    )


@to_polars.register
def _(node: ir.Between, schema: pa.Schema) -> pl.Expr:
    low, high = to_polars(node.low, schema), to_polars(node.high, schema)
    return _comparison_operand(node.operand, schema).is_between(
        low, high, closed="both"
    )


def _string(node: ir.Expr, schema: pa.Schema) -> pl.Expr:
    # The core type rules only let string or untyped (null) operands reach a
    # string position. The cast turns dictionary-encoded strings (Polars
    # Categorical) and untyped nulls into String, which str functions need.
    return to_polars(node, schema).cast(pl.String)


@to_polars.register
def _(node: ir.RegexMatch, schema: pa.Schema) -> pl.Expr:
    return _string(node.operand, schema).str.contains(node.pattern)


@to_polars.register
def _(node: ir.StrLen, schema: pa.Schema) -> pl.Expr:
    return _string(node.operand, schema).str.len_chars()


@to_polars.register
def _(node: ir.IsValidDate, schema: pa.Schema) -> pl.Expr:
    value = _string(node.operand, schema)
    # Parsing alone accepts unpadded fields and year zero in some engines.
    # Constrain the lexical form and Python's calendar range explicitly.
    shape = value.str.contains(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    parsed = value.str.strptime(pl.Date, node.format, strict=False, exact=True)
    valid = shape & value.str.slice(0, 4).ne("0000") & parsed.is_not_null()
    return pl.when(value.is_null()).then(None).otherwise(valid)


@to_polars.register
def _(node: ir.Add, schema: pa.Schema) -> pl.Expr:
    dtype = typecheck.addition_type(node, schema)
    # Broadcast before checked arithmetic, not after it: on an empty table
    # even an overflowing constant sum must have no row on which to fail.
    translate = (
        _row_expression
        if _is_scalar(node.left) and _is_scalar(node.right)
        else to_polars
    )
    left, right = translate(node.left, schema), translate(node.right, schema)
    if pa.types.is_integer(dtype):
        # Int64 addition wraps in Polars. A wide intermediate plus a strict
        # narrowing cast makes overflow visible instead of corrupting values.
        return (left.cast(pl.Int128) + right.cast(pl.Int128)).cast(pl.Int64)
    if pa.types.is_floating(dtype):
        return left.cast(pl.Float64) + right.cast(pl.Float64)
    assert isinstance(dtype, pa.Decimal128Type)
    decimal = pl.Decimal(dtype.precision, dtype.scale)
    return (left.cast(decimal) + right.cast(decimal)).cast(decimal)


@to_polars.register
def _(node: ir.CountTrue, schema: pa.Schema) -> pl.Expr:
    if not node.predicates:
        return pl.lit(0, dtype=pl.Int64)
    return pl.sum_horizontal(
        [_boolean(p, schema).fill_null(False).cast(pl.Int64) for p in node.predicates]
    )


@to_polars.register
def _(node: ir.IsDuplicated, schema: pa.Schema) -> pl.Expr:
    translate = (
        _row_expression if all(_is_scalar(o) for o in node.operands) else to_polars
    )
    keys = [
        translate(operand, schema).alias(f"k{i}")
        for i, operand in enumerate(node.operands)
    ]
    # Polars counts two nulls as duplicates of each other; the IR says a row
    # with a null key is never a duplicate, so those rows become null.
    any_null = pl.any_horizontal([key.is_null() for key in keys])
    duplicated = pl.struct(keys).is_duplicated()
    return pl.when(any_null).then(pl.lit(None, dtype=pl.Boolean)).otherwise(duplicated)


@to_polars.register
def _(node: ir.RowCount, schema: pa.Schema) -> pl.Expr:
    return pl.len()


@to_polars.register
def _(node: ir.Count, schema: pa.Schema) -> pl.Expr:
    return _row_expression(node.operand, schema).count()


@to_polars.register
def _(node: ir.CountWhere, schema: pa.Schema) -> pl.Expr:
    # Summing booleans counts true values; nulls are skipped, as the IR requires.
    return _row_expression(node.predicate, schema).cast(pl.Boolean).sum()


@to_polars.register
def _(node: ir.NUnique, schema: pa.Schema) -> pl.Expr:
    # Polars' n_unique counts null as a value; the IR counts non-null values.
    return _row_expression(node.operand, schema).drop_nulls().n_unique()


@to_polars.register
def _(node: ir.Minimum, schema: pa.Schema) -> pl.Expr:
    # Polars' min skips NaN unless every value is NaN, which matches the total
    # order: NaN is the largest number.
    return _row_expression(node.operand, schema).min()


@to_polars.register
def _(node: ir.Maximum, schema: pa.Schema) -> pl.Expr:
    # Polars' max skips NaN; under the total order NaN is the largest number,
    # so nan_max, which returns NaN when one is present, is used instead.
    return _row_expression(node.operand, schema).nan_max()


@to_polars.register
def _(node: ir.Mean, schema: pa.Schema) -> pl.Expr:
    values = _row_expression(node.operand, schema)
    if typecheck.check(node.operand, schema) is not typecheck.TypeFamily.FLOATING:
        return values.mean()  # integer and decimal sums stay below Float64's limit
    # Polars returns a Float32 column's mean as Float32; widening first keeps
    # Float64 precision.
    values = values.cast(pl.Float64)
    mean = values.mean()
    # The sum of finite values can overflow, though their mean cannot. Then
    # the values are scaled to at most 1 by their largest magnitude, whose
    # mean scaled back is at most that magnitude.
    overflowed = ~mean.is_finite() & values.is_finite().all()
    largest = values.abs().max()
    scaled = (values / largest).sum() / values.count() * largest
    return pl.when(overflowed).then(scaled).otherwise(mean)
