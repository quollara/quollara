"""Type rules for expressions, checked against a dataset's Arrow schema.

A run checks its whole plan once with :func:`check_plan`, before a runtime
computes it, so a type error reads the same on every runtime. Rules speak of
families of Arrow types, such as every kind of string. A column of the Arrow
``null`` type holds only missing values and is accepted wherever any type
is.

A number written in a comparison is read as a value of the other operand's
number type, exactly, by :func:`resolve`; a float compared with a decimal
means the decimal it prints as.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from functools import singledispatch
from math import ceil, floor, isfinite
from typing import Any, assert_never, cast

import pyarrow as pa

from quollara.core import arrow, ir
from quollara.core.errors import IRTypeError
from quollara.core.runtime import ComputeResult, Plan
from quollara.core.words import written

_elements: ContextVar[tuple[pa.Field[pa.DataType], ...]] = ContextVar(
    "element_types", default=()
)


@contextmanager
def element_scope(field: pa.Field[pa.DataType]) -> Iterator[None]:
    """Binds an element's exact declared type while compiling its predicate.

    Args:
        field: Declared element type, nullability and logical metadata.

    Yields:
        None while this binding is the nearest enclosing element. The previous
        scope is restored on exit, including on compilation failure.
    """
    token = _elements.set((field, *_elements.get()))
    try:
        yield
    finally:
        _elements.reset(token)


def list_element(node: ir.Expr, schema: pa.Schema) -> pa.Field[pa.DataType]:
    """Returns a list operand's declared element type, rejecting other types.

    Args:
        node: A list-valued column, selected field or selected element.
        schema: Declared root columns; enclosing elements use element_scope.

    Returns:
        The exact declared value field, including metadata and nullability.

    Raises:
        IRTypeError: If the path is invalid or its type is not a declared list.
    """
    dtype = arrow.value_type(access_field(node, schema).type)
    if not arrow.is_list(dtype):
        raise IRTypeError(f"list predicate expects a list, but {node} is {dtype}")
    return cast("pa.Field[pa.DataType]", cast(Any, dtype).value_field)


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
    values = arrow.value_type(arrow_type)
    return next(
        (family for matches, family in _FAMILIES if matches(values)),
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
        case _:
            assert_never(value)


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


@dataclass(frozen=True, slots=True)
class CheckedPlan:
    """A plan reduced to its well-typed keys, and why the others were left out.

    Attributes:
        plan: The metrics, failing-row conditions, and scopes that type-check.
        errors: For each key left out, the message for its check.
    """

    plan: Plan
    errors: Mapping[str, str]

    def completed(self, computed: ComputeResult) -> ComputeResult:
        """Returns what a runtime computed, with the keys left out as errors.

        Args:
            computed: The runtime's result for :attr:`plan`.

        Returns:
            A result with a value or an error for every key of the original
            plan.
        """
        return ComputeResult(
            row_count=computed.row_count,
            values=computed.values,
            errors={**self.errors, **computed.errors},
            failing_rows=computed.failing_rows,
            pending_rows=computed.pending_rows,
        )


def check_plan(
    plan: Plan, schema: pa.Schema, unreadable: Mapping[str, str] | None = None
) -> CheckedPlan:
    """Type-checks every metric, condition, and scope in a plan, once.

    Each key is checked on its own, so one key's error never affects
    another's. A key whose ``where=`` condition fails gets that condition's
    error instead of its own. Numbers in the keys kept are read with
    :func:`resolve`.

    Args:
        plan: Everything a run asks a runtime to compute.
        schema: The Arrow schema of what the runtime read.
        unreadable: Columns the source could not read as declared, with why.
            A key that reads one is an error.

    Returns:
        The plan's well-typed keys, with their scopes, and an error for every
        key left out.
    """
    unread = unreadable or {}
    errors: dict[str, str] = {}
    metrics = _well_typed(plan.metrics, schema, check, unread, errors)
    conditions = _well_typed(plan.failing_rows, schema, check_predicate, unread, errors)
    broken: dict[ir.Expr, str] = {}
    resolved_scopes: dict[ir.Expr, ir.Expr] = {}
    for scope in dict.fromkeys(plan.scopes.values()):
        problem = _type_error(scope, schema, check_scope, unread)
        if problem is not None:
            broken[scope] = about_where(problem)
        else:
            resolved_scopes[scope] = resolve(scope, schema)
    scopes: dict[str, ir.Expr] = {}
    for key, scope in plan.scopes.items():
        if scope in broken:
            errors[key] = broken[scope]
            metrics.pop(key, None)
            conditions.pop(key, None)
        elif key in metrics or key in conditions:
            scopes[key] = resolved_scopes[scope]
    checked = Plan(
        metrics=metrics,
        failing_rows=conditions,
        failing_rows_limit=plan.failing_rows_limit,
        scopes=scopes,
    )
    return CheckedPlan(checked, errors)


def check_rows(
    node: ir.Expr, schema: pa.Schema, unreadable: Mapping[str, str] | None = None
) -> ir.Expr:
    """Checks a suite's ``where=`` condition, which selects the rows a run reads.

    It is checked as a check's ``where=`` is, so its messages read the same.

    Args:
        node: The condition that selects the rows a run checks.
        schema: The Arrow schema of the dataset.
        unreadable: Columns the source could not read as declared, with why.

    Returns:
        The condition, with its numbers read as :func:`resolve` reads them.

    Raises:
        IRTypeError: If the condition reads a column that could not be read,
            does not type-check, or is not boolean. The message starts with
            ``where=``.
    """
    problem = _type_error(node, schema, check_scope, unreadable or {})
    if problem is not None:
        raise IRTypeError(about_where(problem))
    return resolve(node, schema)


def about_where(message: str) -> str:
    """Returns a message about a ``where=`` condition, naming it once.

    Args:
        message: A problem with the condition that limits a check to some rows.

    Returns:
        The message, starting with ``where=``.
    """
    return message if message.startswith("where=") else f"where=: {message}"


def resolve[N: ir.Node](node: N, schema: pa.Schema) -> N:
    """Reads comparison literals in the other operand's number family.

    The original tree is never changed. Comparisons nested in expressions,
    aggregations, and tuples of operands are resolved in the same way.

    Args:
        node: A well-typed expression or aggregation to resolve.
        schema: The Arrow schema of the dataset it will run against.

    Returns:
        The tree with cross-family numeric literals replaced by their exact
        read values. Literals of the same family remain unchanged.

    Raises:
        IRTypeError: If a comparison's numeric literal cannot be read exactly
            in the other operand's family.
    """
    if isinstance(node, (ir.ListAll, ir.ListAny)):
        operand = resolve(node.operand, schema)
        with element_scope(list_element(operand, schema)):
            predicate = resolve(node.predicate, schema)
        return replace(node, operand=operand, predicate=predicate)
    resolved = ir.rebuild(node, lambda child: resolve(child, schema))
    if isinstance(resolved, ir.Compare):
        operator = str(resolved.op)
        left, right = _comparable(resolved.left, resolved.right, operator, schema)
        return replace(resolved, left=left, right=right)
    if isinstance(resolved, ir.Near):
        left, right = _near_operands(resolved, schema)
        return replace(resolved, left=left, right=right)
    if isinstance(resolved, ir.Between):
        low, high = _between_bounds(resolved, schema)
        return replace(resolved, low=low, high=high)
    if isinstance(resolved, ir.IsIn):
        operand = resolved.operand
        values = tuple(
            _comparable(operand, value, "is_in", schema)[1] for value in resolved.values
        )
        return replace(resolved, values=values)
    return resolved


def addition_type(node: ir.Add, schema: pa.Schema) -> pa.DataType:
    """Returns the exact Arrow type an addition computes in, as Add defines it.

    Args:
        node: The addition expression.
        schema: The Arrow schema of its input columns.

    Returns:
        Int64, Float64, or Decimal128 with the precision and scale specified
        by :class:`quollara.core.ir.Add`.

    Raises:
        IRTypeError: If the operands cannot be added without an unsupported
            conversion, or the decimal result could exceed precision 38.
    """
    a = _addition_operand_type(node.left, schema)
    b = _addition_operand_type(node.right, schema)
    if pa.types.is_null(a):
        a = b
    if pa.types.is_null(b):
        b = a
    if pa.types.is_null(a):
        return pa.int64()
    if pa.types.is_signed_integer(a) and pa.types.is_signed_integer(b):
        return pa.int64()
    if a in (pa.float32(), pa.float64()) and b in (pa.float32(), pa.float64()):
        return pa.float64()
    if pa.types.is_decimal128(a) and pa.types.is_decimal128(b):
        if a.scale != b.scale or a.scale < 0:
            raise IRTypeError(
                f"add requires decimal128 operands with the same nonnegative "
                f"scale, but got {a} and {b}"
            )
        precision = max(a.precision, b.precision) + 1
        if precision > 38:
            raise IRTypeError(
                f"add requires decimal precision {precision}, exceeding the "
                "portable maximum 38"
            )
        return pa.decimal128(precision, a.scale)
    raise IRTypeError(
        f"add requires two signed integers, two Float32/Float64 values, or two "
        f"same-scale decimal128 values, but got {a} and {b}; implicit mixed "
        "numeric conversions are not supported"
    )


def has_rule(node_type: type[ir.Node]) -> bool:
    """Reports whether a type rule is registered for ``node_type``."""
    return _infer.dispatch(node_type) is not _infer.dispatch(ir.Node)


def access_field(node: ir.Expr, schema: pa.Schema) -> pa.Field[pa.DataType]:
    """Resolves a column/field/element path to its exact declared value type.

    Navigation composes recursively. No field name is parsed as a path. Field
    nullability includes its parent; element access is nullable because its
    offset can be out of range. Metadata belongs to the selected field only.

    Args:
        node: A column, struct-field selection, or list-element selection.
        schema: Declared root columns.

    Returns:
        The selected field, with its exact type and metadata.

    Raises:
        IRTypeError: If a name is missing/ambiguous or a container has the
            wrong type. Untyped null columns need a declared container type.
    """
    if isinstance(node, ir.Element):
        if node.binding is not None or node.depth >= len(_elements.get()):
            raise IRTypeError("element is outside its list predicate binding")
        return _elements.get()[node.depth]
    if isinstance(node, ir.Col):
        matches = schema.names.count(node.name)
        if not matches:
            raise IRTypeError(f"column {node.name!r} not found")
        if matches > 1:
            raise IRTypeError(
                f"column {node.name!r} is ambiguous: the dataset has {matches} "
                "columns with that name"
            )
        return schema.field(node.name)
    if isinstance(node, ir.Field):
        parent = access_field(node.operand, schema)
        dtype = arrow.value_type(parent.type)
        if not pa.types.is_struct(dtype):
            raise IRTypeError(f"field expects a struct, but {node.operand} is {dtype}")
        indices = dtype.get_all_field_indices(node.name)
        if not indices:
            raise IRTypeError(f"field {node.name!r} not found in {node.operand}")
        if len(indices) > 1:
            raise IRTypeError(f"field {node.name!r} is ambiguous in {node.operand}")
        child: pa.Field[pa.DataType] = dtype.field(indices[0])
        return child.with_nullable(parent.nullable or child.nullable)
    if isinstance(node, ir.ListGet):
        parent = access_field(node.operand, schema)
        dtype = arrow.value_type(parent.type)
        if not arrow.is_list(dtype):
            raise IRTypeError(f"list_get expects a list, but {node.operand} is {dtype}")
        element: pa.Field[pa.DataType] = cast(Any, dtype).value_field
        return element.with_nullable(True)
    raise IRTypeError(f"{node} is not a column, struct field, or list element")


@singledispatch
def _infer(node: ir.Node, schema: pa.Schema) -> TypeFamily:
    raise IRTypeError(f"IR node {type(node).__name__!r} has no type rule")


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
def _(node: ir.Element, schema: pa.Schema) -> TypeFamily:
    return family_of(access_field(node, schema).type)


@_infer.register
def _(node: ir.ListAll | ir.ListAny, schema: pa.Schema) -> TypeFamily:
    field = list_element(node.operand, schema)
    if any(isinstance(child, ir.IsDuplicated) for child in ir.walk(node.predicate)):
        raise IRTypeError(
            "dataset window operations are not allowed inside list predicates"
        )
    with element_scope(field):
        _expect_boolean(node.predicate, "list predicate", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.Field, schema: pa.Schema) -> TypeFamily:
    return family_of(access_field(node, schema).type)


@_infer.register
def _(node: ir.ListGet, schema: pa.Schema) -> TypeFamily:
    return family_of(access_field(node, schema).type)


@_infer.register
def _(node: ir.ListLen, schema: pa.Schema) -> TypeFamily:
    dtype = arrow.value_type(access_field(node.operand, schema).type)
    if not arrow.is_list(dtype):
        raise IRTypeError(f"list_len expects a list, but {node.operand} is {dtype}")
    return TypeFamily.INTEGER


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
    _comparable(node.left, node.right, str(node.op), schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.Near, schema: pa.Schema) -> TypeFamily:
    _near_operands(node, schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.IsIn, schema: pa.Schema) -> TypeFamily:
    _infer(node.operand, schema)
    for value in node.values:
        _comparable(node.operand, value, "is_in", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.Between, schema: pa.Schema) -> TypeFamily:
    _between_bounds(node, schema)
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
def _(node: ir.IsValidDate, schema: pa.Schema) -> TypeFamily:
    _expect(node.operand, {TypeFamily.STRING}, "a string", "is_valid_date", schema)
    return TypeFamily.BOOLEAN


@_infer.register
def _(node: ir.CountTrue, schema: pa.Schema) -> TypeFamily:
    for predicate in node.predicates:
        _expect_boolean(predicate, "count_true", schema)
    return TypeFamily.INTEGER


@_infer.register
def _(node: ir.Add, schema: pa.Schema) -> TypeFamily:
    return family_of(addition_type(node, schema))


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


def _well_typed[N: ir.Node](
    nodes: Mapping[str, N],
    schema: pa.Schema,
    type_check: Callable[[N, pa.Schema], object],
    unread: Mapping[str, str],
    errors: dict[str, str],
) -> dict[str, N]:
    valid: dict[str, N] = {}
    for key, node in nodes.items():
        problem = _type_error(node, schema, type_check, unread)
        if problem is None:
            valid[key] = resolve(node, schema)
        else:
            errors[key] = problem
    return valid


def _type_error[N: ir.Node](
    node: N,
    schema: pa.Schema,
    type_check: Callable[[N, pa.Schema], object],
    unread: Mapping[str, str],
) -> str | None:
    try:
        for name in ir.referenced_columns(node):
            if name in unread:
                return f"column {name!r} could not be read as declared: {unread[name]}"
        type_check(node, schema)
    except IRTypeError as exc:
        return str(exc)
    except Exception as exc:
        # A plan built by hand can hold anything that is not IR.
        return f"could not type-check: {type(exc).__name__}: {exc}"
    return None


def _addition_operand_type(node: ir.Expr, schema: pa.Schema) -> pa.DataType:
    family = _expect(node, _NUMERIC, "a number", "add", schema)
    if family is TypeFamily.NULL:
        return pa.null()
    if isinstance(node, (ir.Col, ir.Field, ir.ListGet, ir.Element)):
        return arrow.value_type(access_field(node, schema).type)
    if isinstance(node, ir.Lit):
        if isinstance(node.value, int):
            if not -(2**63) <= node.value < 2**63:
                raise IRTypeError("add integer literals must fit signed Int64")
            return pa.int64()
        if isinstance(node.value, float):
            return pa.float64()
        if isinstance(node.value, Decimal):
            decimal = arrow.decimal_type(node.value)
            if decimal is None:
                raise IRTypeError("add decimal literals must fit decimal128")
            return decimal
    if isinstance(node, ir.Add):
        return addition_type(node, schema)
    if isinstance(node, (ir.StrLen, ir.CountTrue, ir.ListLen)):
        return pa.int64()
    raise IRTypeError(f"add cannot determine the exact numeric type of {node}")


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


def _comparable[L: ir.Expr, R: ir.Expr](
    left: L, right: R, operator: str, schema: pa.Schema
) -> tuple[L | ir.Lit, R | ir.Lit]:
    """Checks that two operands compare, and returns them as they are computed.

    A number literal compared with an operand of another number type is read
    as a value of that type; every other operand is returned as it is.
    """
    a, b = _infer(left, schema), _infer(right, schema)
    if TypeFamily.NULL in (a, b):
        return left, right
    described = (
        f"{_shown(left)} ({_type_of(left, a, schema)}) with "
        f"{_shown(right)} ({_type_of(right, b, schema)})"
    )
    cannot = f"{operator} cannot compare {described}"
    if a in _NUMERIC and b in _NUMERIC:
        if a is b:
            return left, right
        if isinstance(right, ir.Lit) and not isinstance(left, ir.Lit):
            return left, _read_literal(right, a, cannot)
        if isinstance(left, ir.Lit) and not isinstance(right, ir.Lit):
            return _read_literal(left, b, cannot), right
        if isinstance(left, ir.Lit):
            reason = "values of different number types; write both as one type"
        elif isinstance(left, ir.Col) and isinstance(right, ir.Col):
            reason = (
                "columns of different number types; declare one type for "
                "both, such as with schema="
            )
        else:
            reason = (
                "values of different number types; declare one number type "
                "for their columns, such as with schema="
            )
        raise IRTypeError(f"{cannot}: {reason}")
    if a is not b or a not in _SELF_COMPARABLE:
        raise IRTypeError(cannot)
    if a is TypeFamily.TIMESTAMP and _has_time_zone(left, schema) != _has_time_zone(
        right, schema
    ):
        raise IRTypeError(f"{cannot}: only one of them has a time zone")
    return left, right


def _near_operands(node: ir.Near, schema: pa.Schema) -> tuple[ir.Expr, ir.Expr]:
    """Resolves numeric literals and requires floating-point operands."""
    message = (
        "near compares floating-point numbers; integers and decimals are "
        "exact, so use eq"
    )
    # Reject non-floating columns before ordinary comparison resolution can
    # suggest declaring another number family, which near would also reject.
    for operand in (node.left, node.right):
        family = _infer(operand, schema)
        if family not in (TypeFamily.FLOATING, TypeFamily.NULL) and not (
            isinstance(operand, ir.Lit) and family in _NUMERIC
        ):
            raise IRTypeError(message)
    left, right = _comparable(node.left, node.right, "near", schema)
    if any(
        _infer(operand, schema) not in (TypeFamily.FLOATING, TypeFamily.NULL)
        for operand in (left, right)
    ):
        raise IRTypeError(message)
    return left, right


def _read_literal(literal: ir.Lit, family: TypeFamily, cannot: str) -> ir.Lit:
    """Reads a number literal exactly as a value of another number family.

    Raises:
        IRTypeError: If it cannot be read exactly; the message starts with
            ``cannot`` and says why.
    """
    value = literal.value
    assert isinstance(value, int | float | Decimal)  # a number family's literal
    try:
        return ir.Lit(_read_number(value, family))
    except ValueError as exc:
        raise IRTypeError(f"{cannot}: {exc}") from exc


def _read_number(
    value: int | float | Decimal, family: TypeFamily
) -> int | float | Decimal:
    """Reads a cross-family number exactly, or explains why it cannot be read."""
    if isinstance(value, float) and not isfinite(value):
        raise ValueError("it is not finite; write a finite number")
    if family is TypeFamily.INTEGER:
        whole = int(value)
        if whole != value:
            raise ValueError(
                "it is not a whole number; write a whole number, such as "
                f"{floor(value)} or {ceil(value)}"
            )
        return whole
    if family is TypeFamily.DECIMAL:
        return Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    assert family is TypeFamily.FLOATING
    try:
        floating = float(value)
    except OverflowError:
        floating = float("inf")
    if not isfinite(floating) or floating != value:
        advice = (
            "declare the column as an integer or a decimal"
            if isinstance(value, int)
            else f"write it as a float, {floating!r}"
            if isfinite(floating)
            else "declare the column as a decimal"
        )
        raise ValueError(f"a double cannot hold it exactly; {advice}")
    return floating


def _between_bounds(node: ir.Between, schema: pa.Schema) -> tuple[ir.Lit, ir.Lit]:
    """Reads both bounds as values of the operand's type, then checks their order."""
    _, low = _comparable(node.operand, node.low, "between", schema)
    _, high = _comparable(node.operand, node.high, "between", schema)
    if ir.bounds_reversed(low, high):
        raise IRTypeError(
            f"between bounds are reversed: {_shown(low)} is greater than {_shown(high)}"
        )
    return low, high


def _shown(operand: ir.Expr) -> str:
    """Renders an operand as the user wrote it; literals as plain values.

    Literals are written as descriptions write them, such as
    ``2026-01-01 00:00:00+00:00``, with text quoted.
    """
    return written(operand.value) if isinstance(operand, ir.Lit) else str(operand)


def _type_of(operand: ir.Expr, family: TypeFamily, schema: pa.Schema) -> str:
    """Names an operand's type: a column's Arrow type, otherwise its family."""
    if isinstance(operand, (ir.Col, ir.Field, ir.ListGet, ir.Element)):
        return str(access_field(operand, schema).type)
    if family is TypeFamily.TIMESTAMP and isinstance(operand, ir.Lit):
        aware = _has_time_zone(operand, schema)
        return (
            "timestamp with a time zone" if aware else "timestamp without a time zone"
        )
    return str(family)


def _has_time_zone(operand: ir.Expr, schema: pa.Schema) -> bool | None:
    """Whether a timestamp operand has a time zone; None if unknown."""
    if isinstance(operand, (ir.Col, ir.Field, ir.ListGet, ir.Element)):
        dtype = arrow.value_type(access_field(operand, schema).type)
        return pa.types.is_timestamp(dtype) and dtype.tz is not None
    if isinstance(operand, ir.Lit) and isinstance(operand.value, datetime):
        return operand.value.utcoffset() is not None
    return None
