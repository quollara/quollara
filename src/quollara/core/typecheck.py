"""Type rules for the IR, checked against a dataset's Arrow schema.

The runner type-checks every plan with :func:`check_plan`, once, before a
runtime computes it, so a metric either means exactly what the IR specifies
or fails with the same message on every runtime. Engines differ in what they
do with ill-typed input; some, for example, apply ``~`` bitwise to integers
instead of failing.

Rules talk about families of Arrow types rather than exact types, so that
``string``, ``large_string`` and ``string_view`` behave alike. A column of
the Arrow ``null`` type has no type of its own, only missing values. It is
accepted wherever a value of any family is required, and runtimes treat it as
missing values of the required type.

Comparisons between number families are accepted only when one operand is
a literal that can be read exactly in the other operand's family. The pure
:func:`resolve` rewrite gives runtimes and the reference evaluator those same
values; in particular, floats compared with decimals mean the decimal they
print as.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, fields, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from functools import singledispatch
from math import ceil, floor, isfinite
from typing import cast

import pyarrow as pa

from quollara.core import ir
from quollara.core.errors import IRTypeError
from quollara.core.runtime import ComputeResult, Plan
from quollara.core.words import written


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
    changes: dict[str, object] = {}
    for field in fields(node):
        value = getattr(node, field.name)
        if isinstance(value, ir.Node):
            changes[field.name] = resolve(value, schema)
        elif isinstance(value, tuple):
            changes[field.name] = tuple(
                resolve(item, schema) if isinstance(item, ir.Node) else item
                for item in value
            )
    resolved = replace(node, **changes) if changes else node
    if isinstance(resolved, ir.Compare):
        left, right = _expect_comparable(
            resolved.left, resolved.right, str(resolved.op), schema
        )
        return cast(N, replace(resolved, left=left, right=right))
    if isinstance(resolved, ir.Between):
        low, high = _between_bounds(resolved, schema)
        return cast(N, replace(resolved, low=low, high=high))
    if isinstance(resolved, ir.IsIn):
        values = tuple(
            cast(
                ir.Lit,
                _expect_comparable(resolved.operand, value, "is_in", schema)[1],
            )
            for value in resolved.values
        )
        return cast(N, replace(resolved, values=values))
    return resolved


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
        )


def check_plan(plan: Plan, schema: pa.Schema) -> CheckedPlan:
    """Type-checks every metric, condition, and scope in a plan, once.

    Metrics are checked with :func:`check`, failing-row conditions with
    :func:`check_predicate`, and each distinct scope once with
    :func:`check_scope`. A key whose scope fails gets the scope's message,
    which names ``where=``, in place of its own: a filter that cannot be
    computed leaves nothing to compute. Anything in a hand-built plan that is
    not IR is that key's error, not the whole run's (D10).

    Args:
        plan: Everything a run asks a runtime to compute.
        schema: The Arrow schema of what the runtime read.

    Returns:
        The plan's well-typed keys, with their scopes, and an error for every
        key left out.
    """
    errors: dict[str, str] = {}
    metrics = _well_typed(plan.metrics, schema, check, errors)
    conditions = _well_typed(plan.failing_rows, schema, check_predicate, errors)
    broken: dict[ir.Expr, str] = {}
    resolved_scopes: dict[ir.Expr, ir.Expr] = {}
    for scope in dict.fromkeys(plan.scopes.values()):
        problem = _type_error(scope, schema, check_scope)
        if problem is not None:
            broken[scope] = _about_where(problem)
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


def _well_typed[N: ir.Node](
    nodes: Mapping[str, N],
    schema: pa.Schema,
    type_check: Callable[[N, pa.Schema], object],
    errors: dict[str, str],
) -> dict[str, N]:
    valid: dict[str, N] = {}
    for key, node in nodes.items():
        problem = _type_error(node, schema, type_check)
        if problem is None:
            valid[key] = resolve(node, schema)
        else:
            errors[key] = problem
    return valid


def _type_error[N: ir.Node](
    node: N, schema: pa.Schema, type_check: Callable[[N, pa.Schema], object]
) -> str | None:
    try:
        type_check(node, schema)
    except IRTypeError as exc:
        return str(exc)
    except Exception as exc:
        # A plan built by hand can hold anything that is not IR.
        return f"could not type-check: {type(exc).__name__}: {exc}"
    return None


def _about_where(message: str) -> str:
    # Messages from the type rules already name where=; others don't.
    return message if message.startswith("where=") else f"where=: {message}"


def addition_type(node: ir.Add, schema: pa.Schema) -> pa.DataType:
    """Resolves addition's exact output type, including width and precision.

    Type families alone cannot specify overflow or decimal rounding. This
    resolver supplies the physical type needed by runtime translations while
    keeping the type and promotion decisions in core.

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


def _addition_operand_type(node: ir.Expr, schema: pa.Schema) -> pa.DataType:
    family = _expect(node, _NUMERIC, "a number", "add", schema)
    if family is TypeFamily.NULL:
        return pa.null()
    if isinstance(node, ir.Col):
        dtype: pa.DataType = schema.field(node.name).type
        while pa.types.is_dictionary(dtype):
            dtype = dtype.value_type
        return dtype
    if isinstance(node, ir.Lit):
        if isinstance(node.value, int):
            if not -(2**63) <= node.value < 2**63:
                raise IRTypeError("add integer literals must fit signed Int64")
            return pa.int64()
        if isinstance(node.value, float):
            return pa.float64()
        if isinstance(node.value, Decimal):
            _, digits, exponent = node.value.as_tuple()
            # Lit already rejects non-finite Decimals, whose exponent is text.
            assert isinstance(exponent, int)
            scale = max(-exponent, 0)
            precision = max(len(digits) + max(exponent, 0), scale)
            if precision > 38:
                raise IRTypeError("add decimal literals must fit decimal128")
            return pa.decimal128(precision, scale)
    if isinstance(node, ir.Add):
        return addition_type(node, schema)
    if isinstance(node, (ir.StrLen, ir.CountTrue)):
        return pa.int64()
    raise IRTypeError(f"add cannot determine the exact numeric type of {node}")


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
) -> tuple[ir.Expr, ir.Expr]:
    a, b = _infer(left, schema), _infer(right, schema)
    if TypeFamily.NULL in (a, b):
        return left, right
    described = (
        f"{_shown(left)} ({_type_of(left, a, schema)}) with "
        f"{_shown(right)} ({_type_of(right, b, schema)})"
    )
    if a in _NUMERIC and b in _NUMERIC:
        if a is b:
            return left, right
        if isinstance(left, ir.Lit) == isinstance(right, ir.Lit):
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
            raise IRTypeError(f"{operator} cannot compare {described}: {reason}")
        try:
            if isinstance(left, ir.Lit):
                return ir.Lit(_read_number(left.value, b)), right
            assert isinstance(right, ir.Lit)
            return left, ir.Lit(_read_number(right.value, a))
        except ValueError as exc:
            raise IRTypeError(f"{operator} cannot compare {described}: {exc}") from exc
    if a is not b or a not in _SELF_COMPARABLE:
        raise IRTypeError(f"{operator} cannot compare {described}")
    if a is TypeFamily.TIMESTAMP and _has_time_zone(left, schema) != _has_time_zone(
        right, schema
    ):
        raise IRTypeError(
            f"{operator} cannot compare {described}: only one of them has a time zone"
        )
    return left, right


def _read_number(value: ir.LiteralValue, family: TypeFamily) -> int | float | Decimal:
    """Reads a cross-family number exactly, or explains why it cannot be read."""
    assert isinstance(value, int | float | Decimal)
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
    """Checks ordering only after reading bounds in the operand's family."""
    _, low = _expect_comparable(node.operand, node.low, "between", schema)
    _, high = _expect_comparable(node.operand, node.high, "between", schema)
    assert isinstance(low, ir.Lit)
    assert isinstance(high, ir.Lit)
    try:
        reversed_bounds = low.value > high.value  # type: ignore[operator]
    except TypeError:
        # Untyped operands still permit bounds from unrelated families.
        return low, high
    if reversed_bounds:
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
