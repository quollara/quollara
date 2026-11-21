"""Translation of IR nodes into Polars expressions, one per node type.

The runtime supports exactly the node types registered here. Translations
assume the core type rules have passed.
"""

from __future__ import annotations

import functools
import operator
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import singledispatch
from typing import cast

import polars as pl
import pyarrow as pa

from quollara.core import arrow, ir, parse, typecheck
from quollara.core.errors import QuollaraError
from quollara.core.sql import unused_identifier
from quollara.runtimes._patterns import RE2_FLAVOUR


class UnsupportedNodeError(QuollaraError):
    """An IR node has no Polars translation."""


@dataclass(frozen=True)
class _Bindings:
    """What a node reads: declared types, and each enclosing element's value.

    Attributes:
        types: The source schema, and each enclosing element's declared type.
        elements: Each enclosing list predicate's element, as the Polars
            expression that reads it, nearest first.
        invalid: For each column whose values can be invalid, the boolean
            column that is true where its value is.
    """

    types: typecheck.Bindings
    elements: tuple[pl.Expr, ...] = ()
    invalid: Mapping[str, str] = field(default_factory=dict)

    def inside(self, field: pa.Field[pa.DataType], element: pl.Expr) -> _Bindings:
        """The bindings within a list predicate over these elements."""
        return _Bindings(
            self.types.inside(field), (element, *self.elements), self.invalid
        )


def translate(
    node: ir.Node, schema: pa.Schema, invalid: Mapping[str, str] | None = None
) -> pl.Expr:
    """Translates an IR node into an equivalent Polars expression.

    Args:
        node: The node to translate, with all of its descendants.
        schema: The source schema, for exact arithmetic type resolution.
        invalid: For each column whose values can be invalid, the boolean
            column that is true where its value is, which ``ir.fails``
            reads.

    Returns:
        The Polars expression.

    Raises:
        UnsupportedNodeError: If a node in the tree has no translation.
    """
    bindings = _Bindings(typecheck.Bindings(schema), invalid=dict(invalid or {}))
    return to_polars(node, bindings)


@singledispatch
def to_polars(node: ir.Node, bindings: _Bindings) -> pl.Expr:
    """Translates an IR node, with the bindings of where it appears.

    Args:
        node: The node to translate, with all of its descendants.
        bindings: The source schema, and any enclosing list elements.

    Returns:
        The Polars expression.

    Raises:
        UnsupportedNodeError: If a node in the tree has no translation.
    """
    raise UnsupportedNodeError(
        f"polars runtime does not support IR node {type(node).__name__!r}"
    )


@to_polars.register
def _(node: ir.Col, bindings: _Bindings) -> pl.Expr:
    value = pl.col(node.name)
    if node.missing is None:
        return value
    marked = _marked(node, node.missing, value, bindings)
    if marked is None:
        return value
    return pl.when(marked).then(None).otherwise(value)


def _marked(
    node: ir.Col, markers: ir.Markers, value: pl.Expr, bindings: _Bindings
) -> pl.Expr | None:
    """True where a column's value is one of its markers; None for no test.

    A column read from text has had its text markers applied as it was
    read, so only its typed markers are tested here.
    """
    field = bindings.types.schema.field(node.name)
    family = typecheck.family_of(field.type)
    plain = ir.Col(node.name)
    tests = []
    if markers.nan and family is typecheck.TypeFamily.FLOATING:
        tests.append(value.is_nan())
    if markers.empty and family is typecheck.TypeFamily.STRING:
        tests.append(value.eq(pl.lit("")))
    for literal in typecheck.marker_values(markers, field, bindings.types):
        tests.append(to_polars(plain.eq(literal), bindings))
    if not tests:
        return None
    return pl.any_horizontal(tests).fill_null(False)


@to_polars.register
def _(node: ir.Field, bindings: _Bindings) -> pl.Expr:
    expression = to_polars(node.operand, bindings).struct.field(node.name)
    return _navigation_value(node, expression, bindings)


@to_polars.register
def _(node: ir.ListGet, bindings: _Bindings) -> pl.Expr:
    value = to_polars(node.operand, bindings)
    if pa.types.is_fixed_size_list(
        arrow.value_type(typecheck.access_field(node.operand, bindings.types).type)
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
    return _navigation_value(node, expression, bindings)


def _navigation_value(
    node: ir.Expr, expression: pl.Expr, bindings: _Bindings
) -> pl.Expr:
    dtype = arrow.value_type(typecheck.access_field(node, bindings.types).type)
    if pa.types.is_timestamp(dtype) and dtype.tz is not None:
        return expression.dt.convert_time_zone("UTC")
    return expression


@to_polars.register
def _(node: ir.ListLen, bindings: _Bindings) -> pl.Expr:
    value = to_polars(node.operand, bindings)
    dtype = arrow.value_type(typecheck.access_field(node.operand, bindings.types).type)
    if pa.types.is_fixed_size_list(dtype):
        value = value.arr.to_list()
    return value.list.len().cast(pl.Int64)


@to_polars.register
def _(node: ir.Element, bindings: _Bindings) -> pl.Expr:
    if node.binding is not None or node.depth >= len(bindings.elements):
        raise UnsupportedNodeError("element is outside its list predicate binding")
    return _navigation_value(node, bindings.elements[node.depth], bindings)


@to_polars.register
def _(node: ir.ListAll | ir.ListAny, bindings: _Bindings) -> pl.Expr:
    operand = to_polars(node.operand, bindings)
    field = typecheck.list_element(node.operand, bindings.types)
    dtype = arrow.value_type(typecheck.access_field(node.operand, bindings.types).type)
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
        body = _boolean(node.predicate, bindings.inside(field, pl.element()))
        evaluated = operand.list.eval(body)
        return (
            evaluated.list.all(ignore_nulls=False)
            if isinstance(node, ir.ListAll)
            else evaluated.list.any(ignore_nulls=False)
        )

    names = list(bindings.types.schema.names)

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
                    to_polars(selected, bindings),
                    typecheck.access_field(selected, bindings.types).with_name(alias),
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
    # Inside the body, the captured paths are columns of their own.
    body_schema = pa.schema(
        [*bindings.types.schema, *(value[2] for value in captures.values())]
    )
    body_bindings = _Bindings(
        replace(bindings.types, schema=body_schema), bindings.elements
    ).inside(field, pl.col(item_name))
    body = _row_expression(rewritten, body_bindings).cast(pl.Boolean)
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
def _(node: ir.IsNull, bindings: _Bindings) -> pl.Expr:
    value = to_polars(node.operand, bindings)
    if (
        node.nan_is_missing
        and typecheck.check(node.operand, bindings.types)
        is typecheck.TypeFamily.FLOATING
    ):
        return value.is_null() | value.is_nan()
    return value.is_null()


def to_predicate(
    node: ir.Expr, schema: pa.Schema, invalid: Mapping[str, str] | None = None
) -> pl.Expr:
    """Translates a type-checked condition into a Polars boolean expression.

    Args:
        node: A condition that passed ``typecheck.check_predicate``.
        schema: The source schema.
        invalid: As for :func:`translate`.

    Returns:
        A Boolean expression, true where the condition holds.
    """
    bindings = _Bindings(typecheck.Bindings(schema), invalid=dict(invalid or {}))
    return _row_expression(node, bindings).cast(pl.Boolean)


def _is_scalar(node: ir.Expr) -> bool:
    # Most operators preserve scalar operands. Duplicate detection depends on
    # row cardinality even with constant keys, and arithmetic deliberately
    # computes once per row so checked arithmetic never executes on an empty
    # input.
    return not any(
        isinstance(
            n,
            (
                ir.Col,
                ir.Element,
                ir.ListAll,
                ir.ListAny,
                ir.IsDuplicated,
                *ir.ARITHMETIC,
            ),
        )
        for n in ir.walk(node)
    )


def _row_expression(node: ir.Expr, bindings: _Bindings) -> pl.Expr:
    """Broadcasts only a wholly scalar expression to the table's row count."""
    expr = to_polars(node, bindings)
    return pl.repeat(expr, pl.len()) if _is_scalar(node) else expr


def _boolean(node: ir.Expr, bindings: _Bindings) -> pl.Expr:
    # The core type rules only let boolean or untyped (null) operands reach a
    # boolean position, so this cast never turns a number into a boolean. It
    # turns untyped nulls into boolean nulls, which Polars' ~, & and | accept.
    return to_polars(node, bindings).cast(pl.Boolean)


@to_polars.register
def _(node: ir.Not, bindings: _Bindings) -> pl.Expr:
    return ~_boolean(node.operand, bindings)


@to_polars.register
def _(node: ir.And, bindings: _Bindings) -> pl.Expr:
    return _boolean(node.left, bindings) & _boolean(node.right, bindings)


@to_polars.register
def _(node: ir.Or, bindings: _Bindings) -> pl.Expr:
    return _boolean(node.left, bindings) | _boolean(node.right, bindings)


@to_polars.register
def _(node: ir.Lit, bindings: _Bindings) -> pl.Expr:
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
def _(node: ir.Compare, bindings: _Bindings) -> pl.Expr:
    return _COMPARISONS[node.op](
        _comparison_operand(node.left, bindings),
        _comparison_operand(node.right, bindings),
    )


@to_polars.register
def _(node: ir.Near, bindings: _Bindings) -> pl.Expr:
    left = to_polars(node.left, bindings).cast(pl.Float64)
    right = to_polars(node.right, bindings).cast(pl.Float64)
    # The steps and their order are ir.Near's, so every runtime decides the
    # boundary alike.
    sizes: pl.Expr = pl.lit(0.0)
    for position, value in enumerate(node.rounding):
        size = to_polars(value, bindings).cast(pl.Float64).abs()
        sizes = size if position == 0 else sizes + size
    allowed = pl.lit(node.tolerance) + sizes * pl.lit(node.factor)
    finite = sizes.le(pl.lit(ir.MAX_FLOAT64))
    return left.eq(right) | (finite & (left - right).abs().le(allowed))


def _comparison_operand(node: ir.Expr, bindings: _Bindings) -> pl.Expr:
    """Translates a comparison's operand, widening a column so its literal is kept."""
    # Polars converts a literal to the column's type: it rounds a float to
    # Float32, and truncates a time to the column's seconds or milliseconds.
    # Widening to Float64 or to microseconds is exact, and holds every
    # Python literal of that family.
    expression = to_polars(node, bindings)
    if isinstance(node, (ir.Col, ir.Field, ir.ListGet, ir.Element)):
        dtype = arrow.value_type(typecheck.access_field(node, bindings.types).type)
        if pa.types.is_float32(dtype):
            # Add already returns Float64.
            return expression.cast(pl.Float64)
        if (pa.types.is_timestamp(dtype) or pa.types.is_duration(dtype)) and (
            dtype.unit in ("s", "ms")
        ):
            return expression.dt.cast_time_unit("us")
    return expression


@to_polars.register
def _(node: ir.IsIn, bindings: _Bindings) -> pl.Expr:
    operand = _comparison_operand(node.operand, bindings)
    if not node.values:
        return pl.when(operand.is_null()).then(None).otherwise(pl.lit(False))
    # An OR of equality comparisons keeps the same exact comparison semantics
    # without requiring list values to share the column's storage type.
    # any_horizontal uses Kleene logic.
    return pl.any_horizontal(
        [operand.eq(to_polars(value, bindings)) for value in node.values]
    )


@to_polars.register
def _(node: ir.Between, bindings: _Bindings) -> pl.Expr:
    low, high = to_polars(node.low, bindings), to_polars(node.high, bindings)
    return _comparison_operand(node.operand, bindings).is_between(
        low, high, closed="both"
    )


def _string(node: ir.Expr, bindings: _Bindings) -> pl.Expr:
    # The core type rules only let string or untyped (null) operands reach a
    # string position. The cast turns dictionary-encoded strings (Polars
    # Categorical) and untyped nulls into String, which str functions need.
    return to_polars(node, bindings).cast(pl.String)


def rust_pattern(pattern: str) -> str:
    """A pattern the IR accepts, as Rust's regex reads it with the IR's meaning.

    Polars matches with Rust's regex, which reads patterns as RE2 does and
    refuses some that Python reads, such as a brace that starts no repeat.
    """
    return RE2_FLAVOUR.translate(pattern).text


@to_polars.register
def _(node: ir.RegexMatch, bindings: _Bindings) -> pl.Expr:
    # The IR's meaning in Rust's regex, which reads it as RE2 does.
    return _string(node.operand, bindings).str.contains(rust_pattern(node.pattern))


@to_polars.register
def _(node: ir.StrLen, bindings: _Bindings) -> pl.Expr:
    return _string(node.operand, bindings).str.len_chars()


@to_polars.register
def _(node: ir.IsValidDate, bindings: _Bindings) -> pl.Expr:
    value = _string(node.operand, bindings)
    layout = node.layout
    # The shape, with each part's range, comes from the format; parsing it
    # would accept unpadded fields and year zero. Only the calendar check of
    # the day is the engine's, on the date rebuilt as YYYY-MM-DD.
    year = value.str.slice(layout.positions["Y"], 4)
    valid = (
        value.str.len_chars().eq(layout.width)
        & value.str.contains(layout.pattern)
        & year.ne("0000")
    )
    if layout.has_date:
        iso = pl.concat_str(
            [
                year,
                pl.lit("-"),
                value.str.slice(layout.positions["m"], 2),
                pl.lit("-"),
                value.str.slice(layout.positions["d"], 2),
            ]
        )
        parsed = iso.str.strptime(pl.Date, "%Y-%m-%d", strict=False, exact=True)
        valid = valid & parsed.is_not_null()
    return pl.when(value.is_null()).then(None).otherwise(valid)


def _arithmetic_operands(node: ir.Expr, bindings: _Bindings) -> list[pl.Expr]:
    # Broadcast before checked arithmetic, not after it: on an empty table
    # even an overflowing constant result must have no row on which to fail.
    children = _arithmetic_children(node)
    scalar = all(_is_scalar(child) for child in children)
    convert = _row_expression if scalar else to_polars
    return [convert(child, bindings) for child in children]


def _arithmetic_children(node: ir.Expr) -> tuple[ir.Expr, ...]:
    if isinstance(node, (ir.Neg, ir.Abs)):
        return (node.operand,)
    assert isinstance(node, (ir.Add, ir.Sub, ir.Mul, ir.Div))
    return (node.left, node.right)


def _apply(node: ir.Expr, operands: list[pl.Expr]) -> pl.Expr:
    match node:
        case ir.Add():
            return operands[0] + operands[1]
        case ir.Sub():
            return operands[0] - operands[1]
        case ir.Mul():
            return operands[0] * operands[1]
        case ir.Div():
            return operands[0] / operands[1]
        case ir.Abs():
            return operands[0].abs()
    assert isinstance(node, ir.Neg)
    return -operands[0]


def _integer_result(node: ir.Expr, operands: list[pl.Expr]) -> pl.Expr:
    """The exact result in Int128, which an Int64 result fits or fails."""
    wide = [operand.cast(pl.Int128) for operand in operands]
    if isinstance(node, ir.Neg):
        # Polars cannot negate an Int128; subtracting from zero is exact.
        return pl.lit(0, pl.Int128) - wide[0]
    return _apply(node, wide)


def _arithmetic(node: ir.Expr, bindings: _Bindings) -> pl.Expr:
    types = typecheck.arithmetic(node, bindings.types)
    operands = _arithmetic_operands(node, bindings)
    dtype = types.result
    if pa.types.is_integer(dtype):
        # Int64 arithmetic wraps in Polars. A wide intermediate never does; a
        # result that does not fit is missing here, and ir.Fails finds it, so
        # a run never reads it.
        return _integer_result(node, operands).cast(pl.Int64, strict=False)
    if pa.types.is_floating(dtype):
        floats = [operand.cast(pl.Float64) for operand in operands]
        return _apply(node, floats)
    assert isinstance(dtype, pa.Decimal128Type)
    decimal = pl.Decimal(dtype.precision, dtype.scale)
    converted = [
        operand.cast(pl.Decimal(t.precision, t.scale))
        for operand, t in zip(
            operands, cast(tuple[pa.Decimal128Type, ...], types.operands), strict=True
        )
    ]
    if isinstance(node, ir.Mul):
        # Polars keeps the larger operand scale for a product, dropping
        # digits; with the left operand at the result's scale it is exact.
        converted[0] = converted[0].cast(pl.Decimal(38, dtype.scale))
    return _apply(node, converted).cast(decimal)


for _node_type in ir.ARITHMETIC:
    to_polars.register(_node_type, _arithmetic)


@to_polars.register
def _(node: ir.Fails, bindings: _Bindings) -> pl.Expr:
    parts = [_failure(operand, bindings) for operand in node.operands]
    found = [part for part in parts if part is not None]
    if not found:
        return pl.lit(False)
    return functools.reduce(operator.or_, found)


def _failure(node: ir.Expr, bindings: _Bindings) -> pl.Expr | None:
    """True where ``node`` fails on the row, never null; None if it cannot fail."""
    if not ir.can_fail(node, columns=bindings.invalid):
        return None
    parts: list[pl.Expr | None] = []
    if isinstance(node, ir.Col):
        # Its value is invalid there.
        return pl.col(bindings.invalid[node.name])
    if isinstance(node, (ir.ListAll, ir.ListAny)):
        parts.append(_failure(node.operand, bindings))
        if ir.can_fail(node.predicate):
            # A body that fails on any actual element fails the row.
            failing = ir.ListAny(node.operand, ir.Fails((node.predicate,)))
            parts.append(to_polars(failing, bindings).fill_null(False))
        outer = [
            name
            for name in ir.referenced_columns(node.predicate)
            if name in bindings.invalid
        ]
        if outer:
            # The body reads them for each actual element, so they fail a
            # row whose list has one.
            invalid = functools.reduce(
                operator.or_, (pl.col(bindings.invalid[name]) for name in outer)
            )
            length = to_polars(ir.ListLen(node.operand), bindings)
            parts.append((invalid & (length > 0)).fill_null(False))
    elif isinstance(node, ir.Parse):
        parts.append(_failure(node.operand, bindings))
        parts.append(_parsed(node, bindings, invalid=True))
    else:
        for name in node.__dataclass_fields__:
            value = getattr(node, name)
            for child in value if isinstance(value, tuple) else (value,):
                if isinstance(child, ir.Expr):
                    parts.append(_failure(child, bindings))
    if isinstance(node, ir.ARITHMETIC):
        parts.append(_arithmetic_failure(node, bindings))
    found = [part for part in parts if part is not None]
    return functools.reduce(operator.or_, found) if found else None


_INT64_MIN, _INT64_MAX = -(2**63), 2**63 - 1
_EXACT_FLOAT = 2**53


def _arithmetic_failure(node: ir.Expr, bindings: _Bindings) -> pl.Expr | None:
    """True where the operation itself fails on the row, as the IR defines it.

    Computed per row, as the result is: an empty table has no row to fail on.
    """
    types = typecheck.arithmetic(node, bindings.types)
    operands = _arithmetic_operands(node, bindings)
    parts: list[pl.Expr] = []
    if pa.types.is_integer(types.result):
        result = _integer_result(node, operands)
        parts.append((result < _INT64_MIN) | (result > _INT64_MAX))
    # Only where every operand is present: a missing one gives a missing
    # result, never a failure.
    present = functools.reduce(
        operator.and_, [operand.is_not_null() for operand in operands]
    )
    for operand, exact in zip(operands, types.exact_float, strict=True):
        if exact:
            parts.append(present & (operand.cast(pl.Int128).abs() > _EXACT_FLOAT))
    if isinstance(node, ir.Div):
        parts.append(present & (operands[1].cast(pl.Float64) == 0))
    if not parts:
        return None
    return functools.reduce(operator.or_, parts).fill_null(False)


@to_polars.register
def _(node: ir.Parse, bindings: _Bindings) -> pl.Expr:
    return _parsed(node, bindings, invalid=False)


def _parsed(node: ir.Parse, bindings: _Bindings, *, invalid: bool) -> pl.Expr:
    """The parsed values, or where they are invalid, by Quollara's own rules."""
    kind = node.data_type

    def apply(series: pl.Series) -> pl.Series:
        values, failed = parse.parse_values(series.to_arrow(), kind, exact=node.exact)
        chosen = failed if invalid else values.cast(arrow.in_utc(values.type))
        return cast(pl.Series, pl.from_arrow(chosen))

    dtype = pl.Boolean if invalid else _polars_type(kind)
    operand = _row_expression(node.operand, bindings)
    return operand.map_batches(apply, return_dtype=dtype, is_elementwise=True)


def _polars_type(kind: pa.DataType) -> pl.DataType:
    """The Polars type parsed values of an Arrow type load as."""
    empty = cast(pl.Series, pl.from_arrow(pa.array([], arrow.in_utc(kind))))
    return empty.dtype


@to_polars.register
def _(node: ir.CountTrue, bindings: _Bindings) -> pl.Expr:
    if not node.predicates:
        return pl.lit(0, dtype=pl.Int64)
    return pl.sum_horizontal(
        [_boolean(p, bindings).fill_null(False).cast(pl.Int64) for p in node.predicates]
    )


@to_polars.register
def _(node: ir.IsDuplicated, bindings: _Bindings) -> pl.Expr:
    convert = (
        _row_expression if all(_is_scalar(o) for o in node.operands) else to_polars
    )
    keys = [
        convert(operand, bindings).alias(f"k{i}")
        for i, operand in enumerate(node.operands)
    ]
    # Polars counts two nulls as duplicates of each other; the IR says a row
    # with a null key is never a duplicate, so those rows become null.
    any_null = pl.any_horizontal([key.is_null() for key in keys])
    duplicated = pl.struct(keys).is_duplicated()
    return pl.when(any_null).then(pl.lit(None, dtype=pl.Boolean)).otherwise(duplicated)


@to_polars.register
def _(node: ir.RowCount, bindings: _Bindings) -> pl.Expr:
    return pl.len()


@to_polars.register
def _(node: ir.Count, bindings: _Bindings) -> pl.Expr:
    return _row_expression(node.operand, bindings).count()


@to_polars.register
def _(node: ir.CountWhere, bindings: _Bindings) -> pl.Expr:
    # Summing booleans counts true values; nulls are skipped, as the IR requires.
    return _row_expression(node.predicate, bindings).cast(pl.Boolean).sum()


@to_polars.register
def _(node: ir.NUnique, bindings: _Bindings) -> pl.Expr:
    # Polars' n_unique counts null as a value; the IR counts non-null values.
    return _row_expression(node.operand, bindings).drop_nulls().n_unique()


@to_polars.register
def _(node: ir.Minimum, bindings: _Bindings) -> pl.Expr:
    # Polars' min skips NaN unless every value is NaN, which matches the total
    # order: NaN is the largest number.
    return _row_expression(node.operand, bindings).min()


@to_polars.register
def _(node: ir.Maximum, bindings: _Bindings) -> pl.Expr:
    # Polars' max skips NaN; under the total order NaN is the largest number,
    # so nan_max, which returns NaN when one is present, is used instead.
    return _row_expression(node.operand, bindings).nan_max()


@to_polars.register
def _(node: ir.Mean, bindings: _Bindings) -> pl.Expr:
    values = _row_expression(node.operand, bindings)
    if (
        typecheck.check(node.operand, bindings.types)
        is not typecheck.TypeFamily.FLOATING
    ):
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
