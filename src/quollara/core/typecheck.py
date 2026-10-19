"""Type rules for the IR, checked against a dataset's Arrow schema.

Every runtime type-checks metrics with :func:`check` before computing them, so
a metric either means exactly what the IR specifies or fails with the same
message on every runtime. Engines differ in what they do with ill-typed input:
Polars, for example, applies ``~`` bitwise to integers instead of failing.

Rules talk about families of Arrow types rather than exact types, so that
``string``, ``large_string`` and ``string_view`` behave alike. A column of
the Arrow ``null`` type has no type of its own, only missing values. It is
accepted wherever a value of any family is required, and runtimes treat it as
missing values of the required type.
"""

from __future__ import annotations

from collections.abc import Callable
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

_BOOLEAN_OR_NULL = (TypeFamily.BOOLEAN, TypeFamily.NULL)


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


def _expect_boolean(operand: ir.Expr, operator: str, schema: pa.Schema) -> None:
    family = _infer(operand, schema)
    if family in _BOOLEAN_OR_NULL:
        return
    if isinstance(operand, ir.Col):
        actual = schema.field(operand.name).type
        raise IRTypeError(f"{operator} expects a boolean, but {operand} is {actual}")
    raise IRTypeError(f"{operator} expects a boolean, but {operand} is {family}")
