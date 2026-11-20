"""PostgreSQL SQL with the IR's semantics."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import cast

import pyarrow as pa

from quollara.core import ir, typecheck
from quollara.core.sql import SqlParameter
from quollara.runtimes._sql import arithmetic, dates, rounding
from quollara.runtimes._sql.compiler import (
    SqlAggregate,
    SqlSyntax,
    SqlValue,
    UnsupportedSqlError,
)
from quollara.runtimes._sql.patterns import POSTGRESQL, translated

_DOUBLE = "double precision"
_NAN = "'NaN'::double precision"
_INFINITY = "'Infinity'::double precision"
_INT64 = (-(2**63), 2**63 - 1)

# The SQL text marks a parameter's name; the source sends it as $n.
_MARK = "\x01"


def _float(value: SqlValue) -> str:
    return f"CAST({value.text} AS {_DOUBLE})"


def _key(value: SqlValue) -> str:
    """A value as compared, counted and grouped: text by its code points.

    PostgreSQL's floats already hold the IR's order: NaN equals NaN and is
    greater than every other value.
    """
    if pa.types.is_string(value.type) or pa.types.is_large_string(value.type):
        return f'({value.text} COLLATE "C")'
    if pa.types.is_floating(value.type):
        return _float(value)
    return value.text


def _compare(op: ir.CompareOp, a: SqlValue, b: SqlValue) -> str:
    symbol = {
        ir.CompareOp.EQ: "=",
        ir.CompareOp.NE: "<>",
        ir.CompareOp.LT: "<",
        ir.CompareOp.LE: "<=",
        ir.CompareOp.GT: ">",
        ir.CompareOp.GE: ">=",
    }[op]
    if pa.types.is_floating(a.type) or pa.types.is_floating(b.type):
        return f"({_float(a)} {symbol} {_float(b)})"
    return f"({_key(a)} {symbol} {_key(b)})"


def _is_nan(text: str) -> str:
    return f"({text} = {_NAN})"


_DATES = dates.DateSql(
    length_is=lambda value, width: f"char_length({value}) = {width}",
    shape=lambda value, layout: f"(({value}) COLLATE \"C\") ~ '{layout.pattern}'",
    part=lambda value, start, width: f"substr({value}, {start + 1}, {width})",
    text=lambda text: f"'{text}'",
    join=lambda parts: f"concat({', '.join(parts)})",
    calendar=lambda iso: f"pg_input_is_valid({iso}, 'date')",
)

_SIGN = {ir.Add: "+", ir.Sub: "-", ir.Mul: "*", ir.Div: "/"}


def _power(exponent: int) -> str:
    return rounding.double(2.0**exponent, _DOUBLE)


def _float_operation(node: ir.Expr, a: str, b: str) -> str:
    """IEEE arithmetic, as the IR defines it, where PostgreSQL would raise.

    PostgreSQL raises where finite operands give an infinite result, and
    where a product or quotient of nonzero operands rounds to zero. For a
    sum, a difference and a product, the operands are first scaled by powers
    of two, which is exact, to decide whether that happens; then the result
    is the IEEE one, an infinity or a zero of the right sign, and PostgreSQL
    computes every other result itself. Each decision is a nested CASE,
    which PostgreSQL evaluates in order: an AND would not keep a scaled
    operand from underflowing.
    """
    limit = rounding.finite_limit(_DOUBLE)
    finite = f"abs({a}) <= {limit} AND abs({b}) <= {limit}"
    sign = f"(sign({a}) * sign({b}))"
    if isinstance(node, (ir.Add, ir.Sub)):
        return _float_sum(a, b, _SIGN[type(node)])
    huge = rounding.double(ir.MAX_FLOAT64 * 2.0**-1024, _DOUBLE)
    if isinstance(node, ir.Mul):
        native = f"({a} * {b})"
        return (
            f"(CASE WHEN NOT ({finite}) OR {a} = 0 OR {b} = 0 THEN {native} "
            f"WHEN abs({a}) > 1 AND abs({b}) > 1 THEN (CASE WHEN "
            f"abs(({a} * {_power(-512)}) * ({b} * {_power(-512)})) > {huge} "
            f"THEN {sign} * {_INFINITY} ELSE {native} END) "
            # A product rounds to zero only where a factor is under 2**-537;
            # scaled up, it then stays under 2**537.
            f"WHEN abs({a}) < 1 AND abs({b}) < 1 AND (abs({a}) < {_power(-537)} "
            f"OR abs({b}) < {_power(-537)}) THEN (CASE WHEN "
            f"abs(({a} * {_power(537)}) * ({b} * {_power(537)})) <= 0.5 "
            f"THEN {sign} * 0 ELSE {native} END) "
            f"ELSE {native} END)"
        )
    native = f"({a} / NULLIF({b}, 0))"
    infinite = f"{sign} * {_INFINITY}"
    # A quotient overflows only where |b| < 1. A dividend of at least 2**52
    # is scaled down by 2**-1074, and a smaller one overflows only over a
    # divisor under 2**-972, which is scaled up by 2**128: either way the
    # scaled quotient is exact, finite and normal near the limit. Below
    # |b| <= 1 no finite quotient reaches it.
    overflow = (
        f"(CASE WHEN abs({a}) >= {_power(52)} THEN (CASE WHEN "
        f"abs(({a} * {_power(-1074)}) / {b}) > "
        f"{rounding.double(ir.MAX_FLOAT64 * 2.0**-1074, _DOUBLE)} "
        f"THEN {infinite} ELSE {native} END) "
        f"WHEN abs({b}) < {_power(-972)} THEN (CASE WHEN "
        f"abs({a} / ({b} * {_power(128)})) > "
        f"{rounding.double(ir.MAX_FLOAT64 * 2.0**-128, _DOUBLE)} "
        f"THEN {infinite} ELSE {native} END) "
        f"ELSE {native} END)"
    )
    # A quotient rounds to zero only where |b| > 1 and |a| < 2**-51; the
    # dividend scaled up by 2**1074 then stays finite.
    underflow = (
        f"(CASE WHEN abs((({a} * {_power(537)}) * {_power(537)}) / {b}) <= 0.5 "
        f"THEN {sign} * 0 ELSE {native} END)"
    )
    return (
        f"(CASE WHEN NOT ({finite}) OR {a} = 0 OR {b} = 0 THEN {native} "
        f"WHEN abs({b}) < 1 THEN {overflow} "
        f"WHEN abs({b}) > 1 AND abs({a}) < {_power(-51)} THEN {underflow} "
        f"ELSE {native} END)"
    )


def _float_sum(a: str, b: str, op: str = "+") -> str:
    """``a + b`` or ``a - b`` in Float64: an infinity where it overflows.

    Halving is exact for operands of at least 2**-1021, and a sum with a
    smaller one cannot overflow, so the halved sum decides exactly.
    """
    limit = rounding.finite_limit(_DOUBLE)
    native = f"({a} {op} {b})"
    half = f"({a} / 2 {op} {b} / 2)"
    smallest = _power(-1021)
    return (
        f"(CASE WHEN NOT (abs({a}) <= {limit} AND abs({b}) <= {limit} "
        f"AND abs({a}) >= {smallest} AND abs({b}) >= {smallest}) THEN {native} "
        f"WHEN abs({half}) > {rounding.double(ir.MAX_FLOAT64 / 2, _DOUBLE)} "
        f"THEN sign({half}) * {_INFINITY} ELSE {native} END)"
    )


def _arithmetic(
    node: ir.Expr, texts: Sequence[str], bindings: typecheck.Bindings
) -> SqlValue:
    """Lowers arithmetic as the IR defines it, flagging the rows where it fails.

    Integers and decimals are computed exactly as ``numeric`` and range
    checked, so a result that does not fit fails its row. Floats are IEEE
    results, where PostgreSQL would raise too.
    """
    types = typecheck.arithmetic(node, bindings)
    dtype = types.result
    failures = arithmetic.failures(node, types, texts, _DOUBLE)
    if pa.types.is_floating(dtype):
        values = [f"CAST({text} AS {_DOUBLE})" for text in texts]
    else:
        values = [f"CAST({text} AS numeric)" for text in texts]
    if isinstance(node, ir.Neg):
        computed = f"(-{values[0]})"
    elif isinstance(node, ir.Abs):
        computed = f"abs({values[0]})"
    elif pa.types.is_floating(dtype):
        computed = _float_operation(node, values[0], values[1])
    elif isinstance(node, ir.Div):
        # A zero divisor fails the row; NULLIF keeps PostgreSQL from raising.
        computed = f"({values[0]} / NULLIF({values[1]}, 0))"
    else:
        computed = f"({values[0]} {_SIGN[type(node)]} {values[1]})"
    if pa.types.is_floating(dtype):
        return SqlValue(computed, dtype, arithmetic.joined(failures))
    if pa.types.is_integer(dtype):
        low, high = _INT64
        value = (
            f"CASE WHEN {computed} BETWEEN {low} AND {high} "
            f"THEN CAST({computed} AS bigint) END"
        )
    else:
        decimal = cast(pa.Decimal128Type, dtype)
        # Exact at the result's scale, so only its digits can overflow.
        limit = f"1e{decimal.precision - decimal.scale}"
        value = (
            f"CASE WHEN abs({computed}) < {limit} THEN "
            f"CAST({computed} AS numeric({decimal.precision},{decimal.scale})) END"
        )
    present = " AND ".join(f"{text} IS NOT NULL" for text in texts)
    failures.append(f"({present} AND ({value}) IS NULL)")
    return SqlValue(value, dtype, arithmetic.joined(failures))


class PostgreSQLDialect(SqlSyntax):
    """PostgreSQL 16 and newer, independent of the driver."""

    def quote(self, name: str) -> str:
        """Quotes an identifier exactly, including capitals and quotes."""
        if _MARK in name:
            raise UnsupportedSqlError("postgres identifiers cannot hold \\x01")
        return '"' + name.replace('"', '""') + '"'

    def literal(self, parameter: SqlParameter) -> str:
        """Binds a literal as text, cast to its exact type.

        Raises:
            UnsupportedSqlError: If PostgreSQL cannot hold the literal exactly.
        """
        dtype = parameter.type
        name = f"CAST({_MARK}{parameter.name}{_MARK} AS text)"
        if pa.types.is_boolean(dtype):
            kind = "boolean"
        elif pa.types.is_integer(dtype):
            if not isinstance(parameter.value, int) or not (
                _INT64[0] <= parameter.value <= _INT64[1]
            ):
                kind = "numeric"
            else:
                kind = "bigint"
        elif pa.types.is_floating(dtype):
            kind = _DOUBLE
        elif pa.types.is_decimal(dtype):
            if dtype.precision > 1000 or dtype.scale < 0:
                raise UnsupportedSqlError(
                    f"postgres cannot hold the decimal literal type {dtype}"
                )
            kind = f"numeric({dtype.precision},{dtype.scale})"
        elif pa.types.is_string(dtype) or pa.types.is_large_string(dtype):
            if isinstance(parameter.value, str) and "\x00" in parameter.value:
                raise UnsupportedSqlError("postgres text cannot hold NUL")
            return name
        elif pa.types.is_date(dtype):
            kind = "date"
        elif pa.types.is_timestamp(dtype):
            value = parameter.value
            if dtype.tz is not None:
                if isinstance(value, datetime) and value.utcoffset() is None:
                    raise UnsupportedSqlError(
                        "postgres needs a time zone for this timestamp literal"
                    )
                kind = "timestamp(6) with time zone"
            else:
                kind = "timestamp(6)"
        elif pa.types.is_time(dtype):
            if getattr(parameter.value, "tzinfo", None) is not None:
                raise UnsupportedSqlError(
                    "postgres time literals with UTC offsets are unsupported"
                )
            kind = "time(6)"
        else:
            raise UnsupportedSqlError(
                f"postgres cannot hold the literal type {dtype} exactly"
            )
        return f"CAST({name} AS {kind})"

    def expression(
        self, node: ir.Expr, operands: Sequence[SqlValue], bindings: typecheck.Bindings
    ) -> SqlValue:
        """Lowers a type-checked row expression, preserving arithmetic errors.

        Raises:
            UnsupportedSqlError: If the node has no faithful PostgreSQL SQL.
        """
        boolean, integer = pa.bool_(), pa.int64()
        texts = [value.text for value in operands]
        match node:
            case ir.IsNull():
                if node.nan_is_missing and pa.types.is_floating(operands[0].type):
                    return SqlValue(
                        f"(({texts[0]}) IS NULL OR {_is_nan(_float(operands[0]))})",
                        boolean,
                    )
                return SqlValue(f"(({texts[0]}) IS NULL)", boolean)
            case ir.Not():
                return SqlValue(f"(NOT ({texts[0]}))", boolean)
            case ir.And() | ir.Or():
                operator = "AND" if isinstance(node, ir.And) else "OR"
                return SqlValue(f"(({texts[0]}) {operator} ({texts[1]}))", boolean)
            case ir.Compare(op):
                return SqlValue(_compare(op, operands[0], operands[1]), boolean)
            case ir.Near():
                return SqlValue(self._near(node, operands), boolean)
            case ir.IsIn():
                comparisons = [
                    _compare(ir.CompareOp.EQ, operands[0], other)
                    for other in operands[1:]
                ]
                joined = " OR ".join(comparisons) or "FALSE"
                return SqlValue(
                    f"(CASE WHEN {texts[0]} IS NULL THEN NULL ELSE ({joined}) END)",
                    boolean,
                )
            case ir.Between():
                low = _compare(ir.CompareOp.GE, operands[0], operands[1])
                high = _compare(ir.CompareOp.LE, operands[0], operands[2])
                return SqlValue(f"({low} AND {high})", boolean)
            case ir.StrLen():
                return SqlValue(f"CAST(char_length({texts[0]}) AS bigint)", integer)
            case ir.IsValidDate():
                written = dates.written_as(texts[0], node.layout, _DATES)
                return SqlValue(
                    f"(CASE WHEN {texts[0]} IS NULL THEN NULL ELSE {written} END)",
                    boolean,
                )
            case ir.Add() | ir.Sub() | ir.Mul() | ir.Div() | ir.Neg() | ir.Abs():
                return _arithmetic(node, texts, bindings)
            case ir.CountTrue():
                value = (
                    " + ".join(
                        f"(CASE WHEN {text} THEN 1 ELSE 0 END)::bigint"
                        for text in texts
                    )
                    or "CAST(0 AS bigint)"
                )
                return SqlValue(value, integer)
            case ir.IsDuplicated():
                missing = " OR ".join(f"({text}) IS NULL" for text in texts)
                keys = ", ".join(_key(value) for value in operands)
                return SqlValue(
                    f"(CASE WHEN {missing} THEN NULL ELSE "
                    f"COUNT(*) OVER (PARTITION BY {keys}) > 1 END)",
                    boolean,
                )
            case ir.RegexMatch():
                # The IR's meaning in PostgreSQL's regex flavour, as hex text.
                encoded = translated(POSTGRESQL, node.pattern).text.encode().hex()
                pattern = f"convert_from(decode('{encoded}', 'hex'), 'UTF8')"
                return SqlValue(f'(({texts[0]}) COLLATE "C" ~ {pattern})', boolean)
        raise UnsupportedSqlError(
            f"postgres does not support IR node {type(node).__name__!r}"
        )

    def _near(self, node: ir.Near, operands: Sequence[SqlValue]) -> str:
        a, b = (_float(value) for value in operands[:2])
        equal = _compare(ir.CompareOp.EQ, operands[0], operands[1])
        # The sizes are added as the IR adds them: past the limit, infinite.
        sized = rounding.sizes([_float(value) for value in operands[2:]], _float_sum)
        allowed = (
            f"{rounding.double(node.tolerance, _DOUBLE)} + "
            f"({sized} * {rounding.double(node.factor, _DOUBLE)})"
        )
        finite = f"{sized} <= {rounding.finite_limit(_DOUBLE)}"
        half = rounding.double(ir.MAX_FLOAT64 / 2, _DOUBLE)
        # A difference of two finite values can overflow, which PostgreSQL
        # raises; halved, it cannot, and halving is exact at those sizes.
        difference = (
            f"CASE WHEN abs({a}) <= {half} AND abs({b}) <= {half} "
            f"THEN abs({a} - {b}) <= ({allowed}) "
            f"ELSE abs({a} / 2 - {b} / 2) <= ({allowed}) / 2 END"
        )
        return f"(({equal}) OR (CASE WHEN {finite} THEN {difference} ELSE FALSE END))"

    def prepare(
        self, node: ir.Agg, value: SqlValue
    ) -> Mapping[str, str | SqlAggregate]:
        """Computes a mean's scale: its largest finite magnitude."""
        if not isinstance(node, ir.Mean):
            return {}
        x = _float(value)
        return {
            "scale": SqlAggregate(
                f"MAX(CASE WHEN NOT {_is_nan(x)} AND abs({x}) <> {_INFINITY} "
                f"THEN abs({x}) END)"
            )
        }

    def count_where(self, predicate: str) -> str:
        """Counts true rows, zero on empty input."""
        return f"COUNT(*) FILTER (WHERE {predicate})"

    def aggregate(
        self, node: ir.Agg, value: SqlValue | None, prepared: Mapping[str, str]
    ) -> str:
        """Reduces values with the IR's exact and approximate contracts.

        Raises:
            UnsupportedSqlError: If the aggregation is not implemented.
        """
        if isinstance(node, ir.RowCount):
            return "COUNT(*)"
        if value is None:
            raise UnsupportedSqlError("postgres aggregation requires an operand")
        x = _key(value)
        match node:
            case ir.Count():
                return f"COUNT({value.text})"
            case ir.CountWhere():
                return self.count_where(self.predicate(value.text))
            case ir.NUnique():
                return f"COUNT(DISTINCT {x})"
            case ir.Minimum():
                # PostgreSQL has no MIN of booleans; false is the lesser.
                if pa.types.is_boolean(value.type):
                    return f"bool_and({x})"
                return f"MIN({x})"
            case ir.Maximum():
                if pa.types.is_boolean(value.type):
                    return f"bool_or({x})"
                return f"MAX({x})"
            case ir.Mean():
                return self._mean(_float(value), prepared["scale"])
        raise UnsupportedSqlError(
            f"postgres does not support aggregation {type(node).__name__!r}"
        )

    def _mean(self, x: str, scale: str) -> str:
        """A mean in Float64 that overflows nowhere and raises nowhere.

        Each value is divided by the largest finite magnitude, so the sum
        cannot overflow. A value under 2**-1000 of that magnitude adds less
        than the mean's accuracy allows, and is counted as zero, since
        PostgreSQL raises where a quotient underflows to zero.
        """
        positive = self.count_where(f"{x} = {_INFINITY}")
        negative = self.count_where(f"{x} = -{_INFINITY}")
        tiny = rounding.double(2.0**-1000, _DOUBLE)
        large = rounding.double(2.0**-22, _DOUBLE)
        ratio = (
            f"CASE WHEN {x} = 0 THEN 0 "
            f"WHEN {scale} > {large} AND abs({x}) < {scale} * {tiny} THEN 0 "
            f"ELSE {x} / NULLIF({scale}, 0) END"
        )
        return (
            f"CASE WHEN COUNT({x}) = 0 THEN NULL "
            f"WHEN {self.count_where(_is_nan(x))} > 0 THEN {_NAN} "
            f"WHEN {positive} > 0 AND {negative} > 0 THEN {_NAN} "
            f"WHEN {positive} > 0 THEN {_INFINITY} "
            f"WHEN {negative} > 0 THEN -{_INFINITY} "
            f"WHEN MAX({scale}) = 0 THEN CAST(0 AS {_DOUBLE}) "
            f"ELSE SUM({ratio}) / COUNT({x}) * MAX({scale}) END"
        )
