"""Snowflake SQL with the IR's semantics."""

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
from quollara.runtimes._sql.patterns import POSIX, translated

_DOUBLE = "FLOAT"
_NAN = "'NaN'::FLOAT"
_INFINITY = "'inf'::FLOAT"
_INT64 = (-(2**63), 2**63 - 1)
_MARK = "\x01"


def _is_text(value: SqlValue) -> bool:
    return pa.types.is_string(value.type) or pa.types.is_large_string(value.type)


def _float(value: SqlValue) -> str:
    return f"CAST({value.text} AS {_DOUBLE})"


def _key(value: SqlValue) -> str:
    """A value as compared, counted and grouped: text by its code points.

    Snowflake's floats already hold the IR's order: NaN equals NaN and is
    greater than every other value.
    """
    if _is_text(value):
        return f"COLLATE({value.text}, 'utf8')"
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


def _part(value: str, start: int, width: int) -> str:
    return f"SUBSTR({value}, {start + 1}, {width})"


_DATES = dates.DateSql(
    length_is=lambda value, width: f"LENGTH({value}) = {width}",
    shape=lambda value, layout: (
        f"REGEXP_LIKE(COLLATE({value}, 'utf8'), '{layout.pattern}')"
    ),
    part=_part,
    text=lambda text: f"'{text}'",
    join=lambda parts: f"CONCAT({', '.join(parts)})",
    # Snowflake's calendar starts in 1582: the rule is computed instead.
    # Snowflake does not evaluate the checks in order: text the shape check
    # refuses reads as missing here, rather than failing the query.
    calendar=lambda iso: dates.gregorian(
        iso, _part, lambda digits: f"TRY_CAST({digits} AS INTEGER)"
    ),
)

_SIGN = {ir.Add: "+", ir.Sub: "-", ir.Mul: "*", ir.Div: "/"}


def _arithmetic(
    node: ir.Expr, texts: Sequence[str], bindings: typecheck.Bindings
) -> SqlValue:
    """Lowers arithmetic as the IR defines it, flagging the rows where it fails.

    Integers and decimals are computed exactly as NUMBER(38) and range
    checked, so a result that does not fit fails its row; floats are
    Snowflake's IEEE doubles.
    """
    types = typecheck.arithmetic(node, bindings)
    dtype = types.result
    failures = arithmetic.failures(node, types, texts, _DOUBLE)
    if pa.types.is_floating(dtype):
        values = [f"CAST({text} AS {_DOUBLE})" for text in texts]
    elif pa.types.is_integer(dtype):
        values = [f"CAST({text} AS NUMBER(38,0))" for text in texts]
    else:
        values = [
            f"CAST({text} AS NUMBER({t.precision},{t.scale}))"
            for text, t in zip(
                texts,
                [cast(pa.Decimal128Type, t) for t in types.operands],
                strict=True,
            )
        ]
    if isinstance(node, ir.Neg):
        computed = f"(-{values[0]})"
    elif isinstance(node, ir.Abs):
        computed = f"ABS({values[0]})"
    elif isinstance(node, ir.Div):
        # A zero divisor fails the row; NULLIF keeps Snowflake from raising.
        computed = f"({values[0]} / NULLIF({values[1]}, 0))"
    else:
        computed = f"({values[0]} {_SIGN[type(node)]} {values[1]})"
    if pa.types.is_floating(dtype):
        return SqlValue(computed, dtype, arithmetic.joined(failures))
    if pa.types.is_integer(dtype):
        low, high = _INT64
        value = f"IFF({computed} BETWEEN {low} AND {high}, {computed}, NULL)"
    else:
        decimal = cast(pa.Decimal128Type, dtype)
        limit = f"1e{decimal.precision - decimal.scale}"
        value = (
            f"IFF(ABS({computed}) < {limit}, "
            f"CAST({computed} AS NUMBER({decimal.precision},{decimal.scale})), NULL)"
        )
    present = " AND ".join(f"{text} IS NOT NULL" for text in texts)
    failures.append(f"({present} AND ({value}) IS NULL)")
    return SqlValue(value, dtype, arithmetic.joined(failures))


class SnowflakeDialect(SqlSyntax):
    """Snowflake SQL, independent of the connector."""

    def quote(self, name: str) -> str:
        """Quotes an identifier exactly, as the catalog keeps it."""
        if _MARK in name:
            raise UnsupportedSqlError("snowflake identifiers cannot hold \\x01")
        return '"' + name.replace('"', '""') + '"'

    def predicate(self, value: str) -> str:
        """Tests a nullable Boolean for truth."""
        return f"COALESCE({value}, FALSE)"

    def literal(self, parameter: SqlParameter) -> str:
        """Binds a literal as text, cast to its exact type.

        Raises:
            UnsupportedSqlError: If Snowflake cannot hold the literal exactly.
        """
        dtype = parameter.type
        name = f"{_MARK}{parameter.name}{_MARK}"
        value = parameter.value
        if pa.types.is_boolean(dtype):
            return f"CAST({name} AS BOOLEAN)"
        if pa.types.is_integer(dtype):
            if isinstance(value, int) and abs(value) >= 10**38:
                raise UnsupportedSqlError("snowflake integers hold at most 38 digits")
            return f"CAST({name} AS NUMBER(38,0))"
        if pa.types.is_floating(dtype):
            return f"CAST({name} AS {_DOUBLE})"
        if pa.types.is_decimal(dtype):
            if dtype.precision > 38 or dtype.scale < 0 or dtype.scale > 37:
                raise UnsupportedSqlError(
                    f"snowflake cannot hold the decimal literal type {dtype}"
                )
            return f"CAST({name} AS NUMBER({dtype.precision},{dtype.scale}))"
        if pa.types.is_string(dtype) or pa.types.is_large_string(dtype):
            return name
        if pa.types.is_date(dtype):
            return f"TO_DATE({name}, 'YYYY-MM-DD')"
        if pa.types.is_timestamp(dtype):
            if dtype.tz is not None:
                if isinstance(value, datetime) and value.utcoffset() is None:
                    raise UnsupportedSqlError(
                        "snowflake needs a time zone for this timestamp literal"
                    )
                return f"TO_TIMESTAMP_TZ({name})"
            return f"TO_TIMESTAMP_NTZ({name})"
        if pa.types.is_time(dtype):
            if getattr(value, "tzinfo", None) is not None:
                raise UnsupportedSqlError("snowflake time literals hold no UTC offset")
            return f"TO_TIME({name})"
        raise UnsupportedSqlError(f"snowflake cannot hold the literal type {dtype}")

    def expression(
        self, node: ir.Expr, operands: Sequence[SqlValue], bindings: typecheck.Bindings
    ) -> SqlValue:
        """Lowers a type-checked row expression, preserving arithmetic errors.

        Raises:
            UnsupportedSqlError: If the node has no faithful Snowflake SQL.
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
                return SqlValue(f"LENGTH({texts[0]})", integer)
            case ir.IsValidDate():
                written = dates.written_as(texts[0], node.layout, _DATES)
                return SqlValue(
                    f"(CASE WHEN {texts[0]} IS NULL THEN NULL ELSE {written} END)",
                    boolean,
                )
            case ir.Add() | ir.Sub() | ir.Mul() | ir.Div() | ir.Neg() | ir.Abs():
                return _arithmetic(node, texts, bindings)
            case ir.CountTrue():
                value = " + ".join(f"IFF({t}, 1, 0)" for t in texts) or "0"
                return SqlValue(f"({value})", integer)
            case ir.IsDuplicated():
                missing = " OR ".join(f"({text}) IS NULL" for text in texts)
                keys = ", ".join(_key(value) for value in operands)
                return SqlValue(
                    f"(CASE WHEN {missing} THEN NULL ELSE "
                    f"COUNT(*) OVER (PARTITION BY {keys}) > 1 END)",
                    boolean,
                )
            case ir.RegexMatch():
                # The IR's meaning in POSIX, as hex text. REGEXP_INSTR
                # searches, where REGEXP_LIKE matches the whole text.
                # REGEXP_INSTR finds nothing in empty text, where a search is
                # a match of the whole text.
                regex = translated(POSIX, node.pattern)
                pattern = f"HEX_DECODE_STRING('{regex.text.encode().hex()}')"
                parameters = "cm" if regex.multiline else "c"
                text = texts[0]
                return SqlValue(
                    f"(CASE WHEN {text} = '' THEN REGEXP_LIKE({text}, {pattern}, "
                    f"'{parameters}') ELSE REGEXP_INSTR({text}, {pattern}, 1, 1, 0, "
                    f"'{parameters}') > 0 END)",
                    boolean,
                )
        raise UnsupportedSqlError(
            f"snowflake does not support IR node {type(node).__name__!r}"
        )

    def _near(self, node: ir.Near, operands: Sequence[SqlValue]) -> str:
        a, b = (_float(value) for value in operands[:2])
        equal = _compare(ir.CompareOp.EQ, operands[0], operands[1])
        sized = rounding.sizes([_float(value) for value in operands[2:]])
        allowed = (
            f"{rounding.double(node.tolerance, _DOUBLE)} + "
            f"({sized} * {rounding.double(node.factor, _DOUBLE)})"
        )
        finite = f"{sized} <= {rounding.finite_limit(_DOUBLE)}"
        return (
            f"(({equal}) OR (CASE WHEN {finite} "
            f"THEN ABS({a} - {b}) <= ({allowed}) ELSE FALSE END))"
        )

    def prepare(
        self, node: ir.Agg, value: SqlValue
    ) -> Mapping[str, str | SqlAggregate]:
        """Computes a mean's scale: its largest finite magnitude."""
        if not isinstance(node, ir.Mean):
            return {}
        x = _float(value)
        return {
            "scale": SqlAggregate(
                f"MAX(CASE WHEN NOT {_is_nan(x)} AND ABS({x}) <> {_INFINITY} "
                f"THEN ABS({x}) END)"
            )
        }

    def count_where(self, predicate: str) -> str:
        """Counts true rows, zero on empty input, where COUNT_IF can give null."""
        return f"COUNT(CASE WHEN {predicate} THEN 1 END)"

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
            raise UnsupportedSqlError("snowflake aggregation requires an operand")
        x = _key(value)
        match node:
            case ir.Count():
                return f"COUNT({value.text})"
            case ir.CountWhere():
                return self.count_where(self.predicate(value.text))
            case ir.NUnique():
                return f"COUNT(DISTINCT {x})"
            case ir.Minimum():
                if pa.types.is_boolean(value.type):
                    return f"BOOLAND_AGG({x})"
                return f"MIN({x})"
            case ir.Maximum():
                if pa.types.is_boolean(value.type):
                    return f"BOOLOR_AGG({x})"
                return f"MAX({x})"
            case ir.Mean():
                return self._mean(_float(value), prepared["scale"])
        raise UnsupportedSqlError(
            f"snowflake does not support aggregation {type(node).__name__!r}"
        )

    def _mean(self, x: str, scale: str) -> str:
        positive = self.count_where(f"{x} = {_INFINITY}")
        negative = self.count_where(f"{x} = -{_INFINITY}")
        return (
            f"CASE WHEN COUNT({x}) = 0 THEN NULL "
            f"WHEN {self.count_where(_is_nan(x))} > 0 THEN {_NAN} "
            f"WHEN {positive} > 0 AND {negative} > 0 THEN {_NAN} "
            f"WHEN {positive} > 0 THEN {_INFINITY} "
            f"WHEN {negative} > 0 THEN -{_INFINITY} "
            f"WHEN MAX({scale}) = 0 THEN CAST(0 AS {_DOUBLE}) "
            f"ELSE SUM({x} / NULLIF({scale}, 0)) / COUNT({x}) * MAX({scale}) END"
        )
