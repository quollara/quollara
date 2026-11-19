"""MySQL SQL with the IR's semantics."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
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

_DOUBLE = "DOUBLE"
_INT64 = (-(2**63), 2**63 - 1)
_MARK = "\x01"

# Binary UTF-8 without padding: code-point order, and trailing spaces count.
_BINARY = "utf8mb4_0900_bin"


def _is_text(value: SqlValue) -> bool:
    return pa.types.is_string(value.type) or pa.types.is_large_string(value.type)


def _float(value: SqlValue) -> str:
    return f"CAST({value.text} AS {_DOUBLE})"


def _key(value: SqlValue) -> str:
    """A value as compared, counted and grouped: text by its code points."""
    if _is_text(value):
        return f"(CONVERT({value.text} USING utf8mb4) COLLATE {_BINARY})"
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


def _calendar(iso: str) -> str:
    """Whether ``YYYY-MM-DD`` digits are a real date, by the Gregorian rule.

    Computed rather than asked of MySQL, whose dates start in the year 1000.
    The shape check before it has made each part digits within its range.
    """
    year = f"CAST(SUBSTRING({iso}, 1, 4) AS UNSIGNED)"
    month = f"CAST(SUBSTRING({iso}, 6, 2) AS UNSIGNED)"
    day = f"CAST(SUBSTRING({iso}, 9, 2) AS UNSIGNED)"
    leap = f"(MOD({year}, 4) = 0 AND (MOD({year}, 100) <> 0 OR MOD({year}, 400) = 0))"
    days = (
        f"CASE WHEN {month} = 2 THEN (CASE WHEN {leap} THEN 29 ELSE 28 END) "
        f"WHEN {month} IN (4, 6, 9, 11) THEN 30 ELSE 31 END"
    )
    return f"({day} BETWEEN 1 AND {days})"


_DATES = dates.DateSql(
    length_is=lambda value, width: f"CHAR_LENGTH({value}) = {width}",
    shape=lambda value, layout: (
        f"REGEXP_LIKE(CONVERT({value} USING utf8mb4) COLLATE {_BINARY}, "
        f"'{layout.pattern}')"
    ),
    part=lambda value, start, width: f"SUBSTRING({value}, {start + 1}, {width})",
    text=lambda text: f"'{text}'",
    join=lambda parts: f"CONCAT({', '.join(parts)})",
    calendar=lambda iso: _calendar(iso),
)

_SIGN = {ir.Add: "+", ir.Sub: "-", ir.Mul: "*", ir.Div: "/"}


def _arithmetic(
    node: ir.Expr, texts: Sequence[str], bindings: typecheck.Bindings
) -> SqlValue:
    """Lowers arithmetic as the IR defines it, flagging the rows where it fails.

    Integers and decimals are computed exactly as DECIMAL(65) and range
    checked, so a result that does not fit fails its row. MySQL's floats
    hold no NaN or infinity: a float result past the largest float is an
    error of the check, as MySQL cannot hold it.
    """
    types = typecheck.arithmetic(node, bindings)
    dtype = types.result
    failures = arithmetic.failures(node, types, texts, _DOUBLE)
    if pa.types.is_floating(dtype):
        values = [f"CAST({text} AS {_DOUBLE})" for text in texts]
    elif pa.types.is_integer(dtype):
        values = [f"CAST({text} AS DECIMAL(65,0))" for text in texts]
    else:
        values = [
            f"CAST({text} AS DECIMAL({t.precision},{t.scale}))"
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
        computed = f"({values[0]} / NULLIF({values[1]}, 0))"
    else:
        computed = f"({values[0]} {_SIGN[type(node)]} {values[1]})"
    if pa.types.is_floating(dtype):
        return SqlValue(computed, dtype, arithmetic.joined(failures))
    if pa.types.is_integer(dtype):
        low, high = _INT64
        value = (
            f"CASE WHEN {computed} BETWEEN {low} AND {high} "
            f"THEN CAST({computed} AS SIGNED) END"
        )
    else:
        decimal = cast(pa.Decimal128Type, dtype)
        limit = f"1e{decimal.precision - decimal.scale}"
        value = (
            f"CASE WHEN ABS({computed}) < {limit} THEN "
            f"CAST({computed} AS DECIMAL({decimal.precision},{decimal.scale})) END"
        )
    present = " AND ".join(f"{text} IS NOT NULL" for text in texts)
    failures.append(f"({present} AND ({value}) IS NULL)")
    return SqlValue(value, dtype, arithmetic.joined(failures))


class MySQLDialect(SqlSyntax):
    """MySQL 8.0.17 and newer, with ANSI_QUOTES, independent of the driver."""

    boolean_type = "SIGNED"

    def quote(self, name: str) -> str:
        """Quotes an identifier exactly, as ANSI_QUOTES reads it."""
        if _MARK in name:
            raise UnsupportedSqlError("mysql identifiers cannot hold \\x01")
        return '"' + name.replace('"', '""') + '"'

    def literal(self, parameter: SqlParameter) -> str:
        """Binds a literal as text, cast to its exact type.

        Raises:
            UnsupportedSqlError: If MySQL cannot hold the literal exactly.
        """
        dtype = parameter.type
        name = f"{_MARK}{parameter.name}{_MARK}"
        value = parameter.value
        if pa.types.is_boolean(dtype):
            return f"CAST({name} AS SIGNED)"
        if pa.types.is_integer(dtype):
            if isinstance(value, int) and _INT64[0] <= value <= _INT64[1]:
                return f"CAST({name} AS SIGNED)"
            return f"CAST({name} AS DECIMAL(65,0))"
        if pa.types.is_floating(dtype):
            if not isinstance(value, float) or not math.isfinite(value):
                raise UnsupportedSqlError("mysql floats hold no NaN or infinity")
            return f"CAST({name} AS {_DOUBLE})"
        if pa.types.is_decimal(dtype):
            if dtype.precision > 65 or dtype.scale < 0 or dtype.scale > 30:
                raise UnsupportedSqlError(
                    f"mysql cannot hold the decimal literal type {dtype}"
                )
            return f"CAST({name} AS DECIMAL({dtype.precision},{dtype.scale}))"
        if pa.types.is_string(dtype) or pa.types.is_large_string(dtype):
            return f"CONVERT({name} USING utf8mb4)"
        if pa.types.is_date(dtype):
            return f"CAST({name} AS DATE)"
        if pa.types.is_timestamp(dtype):
            # A session in UTC reads TIMESTAMP columns in UTC.
            return f"CAST({name} AS DATETIME(6))"
        if pa.types.is_time(dtype):
            if getattr(value, "tzinfo", None) is not None:
                raise UnsupportedSqlError("mysql time literals hold no UTC offset")
            return f"CAST({name} AS TIME(6))"
        raise UnsupportedSqlError(f"mysql cannot hold the literal type {dtype}")

    def expression(
        self, node: ir.Expr, operands: Sequence[SqlValue], bindings: typecheck.Bindings
    ) -> SqlValue:
        """Lowers a type-checked row expression, preserving arithmetic errors.

        Raises:
            UnsupportedSqlError: If the node has no faithful MySQL SQL.
        """
        boolean, integer = pa.bool_(), pa.int64()
        texts = [value.text for value in operands]
        match node:
            case ir.IsNull():
                # MySQL's floats hold no NaN, so missing is null alone.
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
                return SqlValue(f"CAST(CHAR_LENGTH({texts[0]}) AS SIGNED)", integer)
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
                    " + ".join(f"(CASE WHEN {t} THEN 1 ELSE 0 END)" for t in texts)
                    or "0"
                )
                return SqlValue(f"CAST({value} AS SIGNED)", integer)
            case ir.IsDuplicated():
                missing = " OR ".join(f"({text}) IS NULL" for text in texts)
                keys = ", ".join(_key(value) for value in operands)
                return SqlValue(
                    f"(CASE WHEN {missing} THEN NULL ELSE "
                    f"COUNT(*) OVER (PARTITION BY {keys}) > 1 END)",
                    boolean,
                )
            case ir.RegexMatch():
                raise UnsupportedSqlError(
                    "mysql does not match regular expressions with the IR's "
                    "meaning; check the pattern on the Polars runtime"
                )
        raise UnsupportedSqlError(
            f"mysql does not support IR node {type(node).__name__!r}"
        )

    def _near(self, node: ir.Near, operands: Sequence[SqlValue]) -> str:
        """Near, as the IR computes it, where MySQL cannot hold an infinity.

        Halving is exact at the sizes where a sum could overflow, so the
        halved sizes decide whether the sizes are finite, and a halved
        difference is compared with half the tolerance.
        """
        a, b = (_float(value) for value in operands[:2])
        equal = _compare(ir.CompareOp.EQ, operands[0], operands[1])
        halves = [f"({_float(value)} / 2)" for value in operands[2:]]
        sized_half = rounding.sizes(halves)
        half_limit = rounding.double(ir.MAX_FLOAT64 / 2, _DOUBLE)
        allowed = (
            f"{rounding.double(node.tolerance, _DOUBLE)} + "
            f"(({sized_half}) * 2 * {rounding.double(node.factor, _DOUBLE)})"
        )
        difference = (
            f"CASE WHEN ABS({a}) <= {half_limit} AND ABS({b}) <= {half_limit} "
            f"THEN ABS({a} - {b}) <= ({allowed}) "
            f"ELSE ABS({a} / 2 - {b} / 2) <= ({allowed}) / 2 END"
        )
        return (
            f"(({equal}) OR (CASE WHEN ({sized_half}) <= {half_limit} "
            f"THEN {difference} ELSE FALSE END))"
        )

    def prepare(
        self, node: ir.Agg, value: SqlValue
    ) -> Mapping[str, str | SqlAggregate]:
        """Computes a mean's scale: its largest magnitude."""
        if not isinstance(node, ir.Mean):
            return {}
        return {"scale": SqlAggregate(f"MAX(ABS({_float(value)}))")}

    def count_where(self, predicate: str) -> str:
        """Counts true rows, zero on empty input."""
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
            raise UnsupportedSqlError("mysql aggregation requires an operand")
        x = _key(value)
        match node:
            case ir.Count():
                return f"COUNT({value.text})"
            case ir.CountWhere():
                return self.count_where(self.predicate(value.text))
            case ir.NUnique():
                return f"COUNT(DISTINCT {x})"
            case ir.Minimum():
                return f"MIN({x})"
            case ir.Maximum():
                return f"MAX({x})"
            case ir.Mean():
                x = _float(value)
                scale = prepared["scale"]
                return (
                    f"CASE WHEN COUNT({x}) = 0 THEN NULL "
                    f"WHEN MAX({scale}) = 0 THEN CAST(0 AS {_DOUBLE}) "
                    f"ELSE SUM({x} / NULLIF({scale}, 0)) / COUNT({x}) "
                    f"* MAX({scale}) END"
                )
        raise UnsupportedSqlError(
            f"mysql does not support aggregation {type(node).__name__!r}"
        )
