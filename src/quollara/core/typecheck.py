"""Type rules for the IR, checked against a dataset's Arrow schema.

Every runtime type-checks metrics with :func:`check` before computing them, so
a metric either means exactly what the IR specifies or fails with the same
message on every runtime. Engines differ in what they do with ill-typed input;
some, for example, apply ``~`` bitwise to integers instead of failing.

Rules talk about families of Arrow types rather than exact types, so that
``string``, ``large_string`` and ``string_view`` behave alike. A column of
the Arrow ``null`` type has no type of its own, only missing values. It is
accepted wherever a value of any family is required, and runtimes treat it as
missing values of the required type.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from functools import singledispatch

import pyarrow as pa

from quollara.core import ir
from quollara.core.errors import IRTypeError


class TypeFamily(StrEnum):
    """A family of Arrow types that type rules treat alike."""

    BOOLEAN = "boolean"
    INTEGER = "integer"
    FLOATING = "floating"
    DECIMAL = "decimal"
    STRING = "string"
    BINARY = "binary"
    DATE = "date"
    TIMESTAMP = "timestamp"
    TIME = "time"
    DURATION = "duration"
    NESTED = "nested"
    NULL = "null"
    """A column with no type, containing only missing values."""
    OTHER = "other"


def _is_string(arrow_type: pa.DataType) -> bool:
    return (
        pa.types.is_string(arrow_type)
        or pa.types.is_large_string(arrow_type)
        or pa.types.is_string_view(arrow_type)
    )


def _is_binary(arrow_type: pa.DataType) -> bool:
    return (
        pa.types.is_binary(arrow_type)
        or pa.types.is_large_binary(arrow_type)
        or pa.types.is_binary_view(arrow_type)
        or pa.types.is_fixed_size_binary(arrow_type)
    )


_FAMILIES: list[tuple[Callable[[pa.DataType], bool], TypeFamily]] = [
    (pa.types.is_null, TypeFamily.NULL),
    (pa.types.is_boolean, TypeFamily.BOOLEAN),
    (pa.types.is_integer, TypeFamily.INTEGER),
    (pa.types.is_floating, TypeFamily.FLOATING),
    (pa.types.is_decimal, TypeFamily.DECIMAL),
    (_is_string, TypeFamily.STRING),
    (_is_binary, TypeFamily.BINARY),
    (pa.types.is_date, TypeFamily.DATE),
    (pa.types.is_timestamp, TypeFamily.TIMESTAMP),
    (pa.types.is_time, TypeFamily.TIME),
    (pa.types.is_duration, TypeFamily.DURATION),
    (pa.types.is_nested, TypeFamily.NESTED),
]

_NUMERIC = frozenset({TypeFamily.INTEGER, TypeFamily.FLOATING, TypeFamily.DECIMAL})
# Families whose values compare only with values of the same family.
_SELF_COMPARABLE = frozenset(
    {
        TypeFamily.BOOLEAN,
        TypeFamily.STRING,
        TypeFamily.DATE,
        TypeFamily.TIMESTAMP,
        TypeFamily.TIME,
        TypeFamily.DURATION,
    }
)
_ORDERABLE = _NUMERIC | _SELF_COMPARABLE


def family_of(arrow_type: pa.DataType) -> TypeFamily:
    """Returns the family of an Arrow type.

    A dictionary-encoded type belongs to the family of its values.

    Args:
        arrow_type: The Arrow type to classify.

    Returns:
        The type's family, or ``OTHER`` if no family applies.
    """
    if pa.types.is_dictionary(arrow_type):
        return family_of(arrow_type.value_type)
    return next(
        (family for matches, family in _FAMILIES if matches(arrow_type)),
        TypeFamily.OTHER,
    )


def literal_family(value: ir.LiteralValue) -> TypeFamily:
    """Returns the family of a literal's Python value."""
    match value:
        case bool():
            return TypeFamily.BOOLEAN
        case int():
            return TypeFamily.INTEGER
        case float():
            return TypeFamily.FLOATING
        case Decimal():
            return TypeFamily.DECIMAL
        case str():
            return TypeFamily.STRING
        case datetime():
            return TypeFamily.TIMESTAMP
        case date():
            return TypeFamily.DATE
        case time():
            return TypeFamily.TIME
        case timedelta():
            return TypeFamily.DURATION
    raise TypeError(f"unsupported literal type {type(value).__name__}")


def check(node: ir.Node, schema: pa.Schema) -> TypeFamily:
    """Checks that an IR expression is well-typed against a schema.

    Args:
        node: The expression or aggregation to check.
        schema: The Arrow schema of the dataset it will run against.

    Returns:
        The family of the node's result.

    Raises:
        IRTypeError: If a referenced column is missing or ambiguous, an
            operand belongs to the wrong family, or a node has no type rule.
    """
    missing = [c for c in ir.referenced_columns(node) if c not in schema.names]
    if missing:
        names = ", ".join(repr(column) for column in missing)
        noun = "column" if len(missing) == 1 else "columns"
        raise IRTypeError(f"{noun} {names} not found")
    return _infer(node, schema)


def check_predicate(node: ir.Expr, schema: pa.Schema) -> None:
    """Checks that a row-level condition is well-typed and boolean.

    Args:
        node: A rule's failing-row condition.
        schema: The Arrow schema of the dataset it will run against.

    Raises:
        IRTypeError: If the condition does not type-check, or is not boolean,
            for example ``failing_rows expects a boolean, but col('quantity') is
            int64``.
    """
    check(node, schema)
    _expect(node, {TypeFamily.BOOLEAN}, "a boolean", "failing_rows", schema)


def check_scope(node: ir.Expr, schema: pa.Schema) -> None:
    """Checks a check's ``where=`` condition: well-typed and boolean.

    Every message names ``where=``, so a problem with the filter is not
    mistaken for a problem with the check itself.

    Args:
        node: The condition that limits a check to some rows.
        schema: The Arrow schema of the dataset it will run against.

    Raises:
        IRTypeError: If the condition does not type-check, for example
            ``where=: column 'status' not found``, or is not boolean, for
            example ``where= expects a boolean, but col('quantity') is
            int64``.
    """
    try:
        check(node, schema)
    except IRTypeError as exc:
        raise IRTypeError(f"where=: {exc}") from exc
    _expect(node, {TypeFamily.BOOLEAN}, "a boolean", "where=", schema)


@singledispatch
def _infer(node: ir.Node, schema: pa.Schema) -> TypeFamily:
    raise IRTypeError(f"IR node {type(node).__name__!r} has no type rule")


def has_rule(node_type: type[ir.Node]) -> bool:
    """Reports whether a type rule is registered for ``node_type``."""
    return _infer.dispatch(node_type) is not _infer.dispatch(ir.Node)


@_infer.register
def _(node: ir.Col, schema: pa.Schema) -> TypeFamily:
    matches = schema.names.count(node.name)
    if matches > 1:
        raise IRTypeError(
            f"column {node.name!r} is ambiguous: the dataset has {matches} "
            "columns with that name"
        )
    return family_of(schema.field(node.name).type)


@_infer.register
def _(node: ir.Lit, schema: pa.Schema) -> TypeFamily:
    return literal_family(node.value)


@_infer.register
def _(node: ir.IsNull, schema: pa.Schema) -> TypeFamily:
    _infer(node.operand, schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.Not, schema: pa.Schema) -> TypeFamily:
    _expect_boolean(node.operand, "~", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.And, schema: pa.Schema) -> TypeFamily:
    _expect_boolean(node.left, "&", schema)
    _expect_boolean(node.right, "&", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.Or, schema: pa.Schema) -> TypeFamily:
    _expect_boolean(node.left, "|", schema)
    _expect_boolean(node.right, "|", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.Compare, schema: pa.Schema) -> TypeFamily:
    _expect_comparable(node.left, node.right, str(node.op), schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.IsIn, schema: pa.Schema) -> TypeFamily:
    _infer(node.operand, schema)
    for value in node.values:
        _expect_comparable(node.operand, value, "is_in", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.Between, schema: pa.Schema) -> TypeFamily:
    _expect_comparable(node.operand, node.low, "between", schema)
    _expect_comparable(node.operand, node.high, "between", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.RegexMatch, schema: pa.Schema) -> TypeFamily:
    _expect(node.operand, {TypeFamily.STRING}, "a string", "matches", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.StrLen, schema: pa.Schema) -> TypeFamily:
    _expect(node.operand, {TypeFamily.STRING}, "a string", "str_len", schema)
    return TypeFamily.INTEGER


@_infer.register
def _(node: ir.IsDuplicated, schema: pa.Schema) -> TypeFamily:
    for operand in node.operands:
        _expect(operand, _ORDERABLE, "comparable values", "is_duplicated", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.RowCount, schema: pa.Schema) -> TypeFamily:
    return TypeFamily.INTEGER


@_infer.register
def _(node: ir.Count, schema: pa.Schema) -> TypeFamily:
    _infer(node.operand, schema)
    return TypeFamily.INTEGER


@_infer.register
def _(node: ir.CountWhere, schema: pa.Schema) -> TypeFamily:
    _expect_boolean(node.predicate, "count_where", schema)
    return TypeFamily.INTEGER


@_infer.register
def _(node: ir.NUnique, schema: pa.Schema) -> TypeFamily:
    _expect(node.operand, _ORDERABLE, "comparable values", "n_unique", schema)
    return TypeFamily.INTEGER


@_infer.register
def _(node: ir.Minimum, schema: pa.Schema) -> TypeFamily:
    return _expect(node.operand, _ORDERABLE, "an orderable value", "minimum", schema)


@_infer.register
def _(node: ir.Maximum, schema: pa.Schema) -> TypeFamily:
    return _expect(node.operand, _ORDERABLE, "an orderable value", "maximum", schema)


@_infer.register
def _(node: ir.Mean, schema: pa.Schema) -> TypeFamily:
    _expect(node.operand, _NUMERIC, "a number", "mean", schema)
    return TypeFamily.FLOATING


def _expect_boolean(operand: ir.Expr, operator: str, schema: pa.Schema) -> None:
    _expect(operand, {TypeFamily.BOOLEAN}, "a boolean", operator, schema)


def _expect(
    operand: ir.Expr,
    families: Collection[TypeFamily],
    expected: str,
    operator: str,
    schema: pa.Schema,
) -> TypeFamily:
    """Checks an operand's family; untyped (null) operands always pass."""
    family = _infer(operand, schema)
    if family in families or family is TypeFamily.NULL:
        return family
    actual = _type_of(operand, family, schema)
    raise IRTypeError(f"{operator} expects {expected}, but {operand} is {actual}")


def _expect_comparable(
    left: ir.Expr, right: ir.Expr, operator: str, schema: pa.Schema
) -> None:
    a, b = _infer(left, schema), _infer(right, schema)
    if TypeFamily.NULL in (a, b) or (a in _NUMERIC and b in _NUMERIC):
        return
    described = (
        f"{_shown(left)} ({_type_of(left, a, schema)}) with "
        f"{_shown(right)} ({_type_of(right, b, schema)})"
    )
    if a is not b or a not in _SELF_COMPARABLE:
        raise IRTypeError(f"{operator} cannot compare {described}")
    if a is TypeFamily.TIMESTAMP and _has_time_zone(left, schema) != _has_time_zone(
        right, schema
    ):
        raise IRTypeError(
            f"{operator} cannot compare {described}: only one of them has a time zone"
        )


def _shown(operand: ir.Expr) -> str:
    """Renders an operand as the user wrote it; literals as plain values."""
    return repr(operand.value) if isinstance(operand, ir.Lit) else str(operand)


def _type_of(operand: ir.Expr, family: TypeFamily, schema: pa.Schema) -> str:
    """Names an operand's type: a column's Arrow type, otherwise its family."""
    if isinstance(operand, ir.Col):
        return str(schema.field(operand.name).type)
    if family is TypeFamily.TIMESTAMP and isinstance(operand, ir.Lit):
        aware = _has_time_zone(operand, schema)
        return (
            "timestamp with a time zone" if aware else "timestamp without a time zone"
        )
    return str(family)


def _has_time_zone(operand: ir.Expr, schema: pa.Schema) -> bool | None:
    """Whether a timestamp operand has a time zone; None if unknown."""
    if isinstance(operand, ir.Col):
        return schema.field(operand.name).type.tz is not None
    if isinstance(operand, ir.Lit) and isinstance(operand.value, datetime):
        return operand.value.utcoffset() is not None
    return None
