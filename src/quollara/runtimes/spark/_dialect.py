"""Spark SQL implementations of the portable expression semantics."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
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
from quollara.runtimes._sql.patterns import java_pattern


def _numeric(value: SqlValue) -> str:
    return (
        f"CAST({value.text} AS DOUBLE)"
        if pa.types.is_floating(value.type)
        else value.text
    )


_TRY = {ir.Add: "try_add", ir.Sub: "try_subtract", ir.Mul: "try_multiply"}
_SIGN = {ir.Add: "+", ir.Sub: "-", ir.Mul: "*", ir.Div: "/"}
_INT64_MIN = -(2**63)


def _arithmetic(
    node: ir.Expr, texts: Sequence[str], bindings: typecheck.Bindings
) -> SqlValue:
    """Lowers arithmetic as the IR defines it, flagging the rows where it fails."""
    types = typecheck.arithmetic(node, bindings)
    dtype = types.result
    failures = arithmetic.failures(node, types, texts, "DOUBLE")
    if pa.types.is_floating(dtype):
        values = [f"CAST({text} AS DOUBLE)" for text in texts]
        if isinstance(node, ir.Neg):
            value = f"(-{values[0]})"
        elif isinstance(node, ir.Abs):
            value = f"abs({values[0]})"
        elif isinstance(node, ir.Div):
            # try_divide gives null for a zero divisor, where ANSI mode would
            # raise; the row fails there anyway.
            value = f"try_divide({values[0]}, {values[1]})"
        else:
            value = f"({values[0]} {_SIGN[type(node)]} {values[1]})"
        return SqlValue(value, dtype, arithmetic.joined(failures))
    if pa.types.is_integer(dtype):
        values = [f"CAST({text} AS BIGINT)" for text in texts]
    else:
        values = [
            f"CAST({text} AS DECIMAL({t.precision},{t.scale}))"
            for text, t in zip(texts, _decimals(types.operands), strict=True)
        ]
    if isinstance(node, ir.Neg):
        value = f"try_subtract(CAST(0 AS {_sql_type(dtype)}), {values[0]})"
    elif isinstance(node, ir.Abs):
        # abs wraps -2**63 without ANSI mode; it has no Int64 absolute value.
        value = (
            f"CASE WHEN {values[0]} = {_INT64_MIN} THEN NULL ELSE abs({values[0]}) END"
            if pa.types.is_integer(dtype)
            else f"abs({values[0]})"
        )
    else:
        value = f"{_TRY[type(node)]}({values[0]}, {values[1]})"
    if pa.types.is_decimal(dtype):
        value = f"CAST({value} AS {_sql_type(dtype)})"
    present = " AND ".join(f"{v} IS NOT NULL" for v in values)
    failures.append(f"({present} AND {value} IS NULL)")
    return SqlValue(value, dtype, arithmetic.joined(failures))


def _sql_type(dtype: pa.DataType) -> str:
    if isinstance(dtype, pa.Decimal128Type):
        return f"DECIMAL({dtype.precision},{dtype.scale})"
    return "BIGINT"


_DATES = dates.DateSql(
    length_is=lambda value, width: f"length({value}) = {width}",
    shape=lambda value, layout: f"{value} RLIKE '{layout.pattern}'",
    part=lambda value, start, width: f"substring({value}, {start + 1}, {width})",
    text=lambda text: f"'{text}'",
    join=lambda parts: f"concat({', '.join(parts)})",
    calendar=lambda iso: f"try_cast({iso} AS DATE) IS NOT NULL",
)


def _compare(op: ir.CompareOp, a: SqlValue, b: SqlValue) -> str:
    symbol = {"eq": "=", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
    return f"({_numeric(a)} {symbol[op]} {_numeric(b)})"


class SparkDialect(SqlSyntax):
    """Spark 4.0 SQL, with no Spark imports or application configuration."""

    def quote(self, name: str) -> str:
        """Quotes a literal identifier, including dots and backticks."""
        return "`" + name.replace("`", "``") + "`"

    def literal(self, parameter: SqlParameter) -> str:
        """Binds a literal with explicit SQL typing, rejecting lossy transport.

        Args:
            parameter: Exact value and type chosen by the shared compiler.

        Returns:
            A named parameter, optionally cast from its lossless text transport.

        Raises:
            UnsupportedSqlError: If Spark cannot represent the literal exactly.
        """
        dtype, name = parameter.type, f":{parameter.name}"
        if pa.types.is_decimal(dtype):
            if dtype.precision > 38:
                raise UnsupportedSqlError(
                    "spark decimal literals support at most 38 digits"
                )
            return f"CAST({name} AS DECIMAL({dtype.precision},{dtype.scale}))"
        if pa.types.is_timestamp(dtype):
            if isinstance(parameter.value, datetime) and dtype.tz is not None:
                try:
                    parameter.value.astimezone(UTC)
                except (OverflowError, ValueError) as exc:
                    raise UnsupportedSqlError(
                        "spark cannot represent timestamp in UTC"
                    ) from exc
            kind = "TIMESTAMP_LTZ" if dtype.tz is not None else "TIMESTAMP_NTZ"
            return f"CAST({name} AS {kind})"
        if pa.types.is_date(dtype):
            return f"CAST({name} AS DATE)"
        if pa.types.is_time(dtype) or pa.types.is_duration(dtype):
            raise UnsupportedSqlError(
                "spark does not support portable time or duration literals"
            )
        return name

    def list_lambda(
        self, node: ir.ListAll | ir.ListAny, array: SqlValue, name: str, body: SqlValue
    ) -> SqlValue:
        """Evaluates actual elements with Kleene logic and independent errors."""
        binding = self.quote(name)
        function = "forall" if isinstance(node, ir.ListAll) else "exists"
        text = f"{function}({array.text}, {binding} -> {body.text})"
        error = array.error
        if body.error != "FALSE":
            # The value can short-circuit; the independent error reduction
            # still visits later elements. Missing/empty lists have no errors.
            error = (
                f"({error}) OR COALESCE(exists({array.text}, "
                f"{binding} -> {body.error}), FALSE)"
            )
        return SqlValue(text, pa.bool_(), error)

    def expression(
        self, node: ir.Expr, operands: Sequence[SqlValue], bindings: typecheck.Bindings
    ) -> SqlValue:
        """Lowers a type-checked row expression, preserving arithmetic errors.

        Args:
            node: Expression whose children have already been lowered.
            operands: Child values and their exact types.
            bindings: Declared source types, and any enclosing list
                elements, used to resolve exact types.

        Returns:
            SQL value, type, and its own non-null error flag.

        Raises:
            UnsupportedSqlError: If the node has no faithful Spark implementation.
        """
        boolean, integer = pa.bool_(), pa.int64()
        texts = [value.text for value in operands]
        match node:
            case ir.Field():
                return SqlValue(
                    f"({texts[0]}).{self.quote(node.name)}",
                    typecheck.access_field(node, bindings).type,
                )
            case ir.ListLen():
                return SqlValue(
                    f"CASE WHEN {texts[0]} IS NULL THEN NULL "
                    f"ELSE CAST(size({texts[0]}) AS BIGINT) END",
                    integer,
                )
            case ir.ListGet():
                # get() uses zero-based indexing and returns null out of range.
                # A huge negative offset is handled without overflowing addition.
                if node.index < -(2**31) or node.index >= 2**31:
                    offset = "-1"
                else:
                    offset = (
                        f"size({texts[0]}) + ({node.index})"
                        if node.index < 0
                        else str(node.index)
                    )
                return SqlValue(
                    f"get({texts[0]}, {offset})",
                    typecheck.access_field(node, bindings).type,
                )
            case ir.IsNull():
                if node.nan_is_missing and pa.types.is_floating(operands[0].type):
                    return SqlValue(
                        f"(({texts[0]}) IS NULL OR isnan({texts[0]}))", boolean
                    )
                return SqlValue(f"({texts[0]}) IS NULL", boolean)
            case ir.Not():
                return SqlValue(f"NOT ({texts[0]})", boolean)
            case ir.And() | ir.Or():
                operator = "AND" if isinstance(node, ir.And) else "OR"
                return SqlValue(f"({texts[0]}) {operator} ({texts[1]})", boolean)
            case ir.Compare(op):
                return SqlValue(_compare(op, operands[0], operands[1]), boolean)
            case ir.Near():
                a, b = (_numeric(value) for value in operands[:2])
                sized = rounding.sizes([_numeric(value) for value in operands[2:]])
                allowed = (
                    f"{rounding.double(node.tolerance, 'DOUBLE')} + "
                    f"({sized} * {rounding.double(node.factor, 'DOUBLE')})"
                )
                finite = f"{sized} <= {rounding.finite_limit('DOUBLE')}"
                return SqlValue(
                    f"(({a} = {b}) OR ({finite} AND abs({a} - {b}) <= {allowed}))",
                    boolean,
                )
            case ir.IsIn():
                comparisons = [
                    _compare(ir.CompareOp.EQ, operands[0], other)
                    for other in operands[1:]
                ]
                joined = " OR ".join(comparisons) or "FALSE"
                return SqlValue(
                    f"CASE WHEN {texts[0]} IS NULL THEN NULL ELSE ({joined}) END",
                    boolean,
                )
            case ir.Between():
                low = _compare(ir.CompareOp.GE, operands[0], operands[1])
                high = _compare(ir.CompareOp.LE, operands[0], operands[2])
                return SqlValue(f"{low} AND {high}", boolean)
            case ir.RegexMatch():
                # Hex encodes the adapted pattern without SQL string-escape
                # ambiguities or embedding executable user text.
                adapted = java_pattern(node.pattern, unix_lines=True)
                encoded = adapted.encode("utf-8").hex()
                pattern = f"decode(unhex('{encoded}'), 'UTF-8')"
                return SqlValue(f"regexp_like({texts[0]}, {pattern})", boolean)
            case ir.StrLen():
                return SqlValue(f"CAST(length({texts[0]}) AS BIGINT)", integer)
            case ir.IsValidDate():
                a = texts[0]
                written = dates.written_as(a, node.layout, _DATES)
                return SqlValue(
                    f"CASE WHEN {a} IS NULL THEN NULL ELSE {written} END", boolean
                )
            case ir.Add() | ir.Sub() | ir.Mul() | ir.Div() | ir.Neg() | ir.Abs():
                return _arithmetic(node, texts, bindings)
            case ir.CountTrue():
                value = " + ".join(f"IF({text}, 1L, 0L)" for text in texts) or "0L"
                return SqlValue(value, integer)
            case ir.IsDuplicated():
                missing = " OR ".join(f"({text}) IS NULL" for text in texts)
                return SqlValue(
                    f"CASE WHEN {missing} THEN NULL ELSE "
                    f"COUNT(*) OVER (PARTITION BY {', '.join(texts)}) > 1 END",
                    boolean,
                )
        raise UnsupportedSqlError(
            f"spark does not support IR node {type(node).__name__!r}"
        )

    def prepare(
        self, node: ir.Agg, value: SqlValue
    ) -> Mapping[str, str | SqlAggregate]:
        """Computes a mean's scale with a distributed scalar aggregation."""
        if not isinstance(node, ir.Mean):
            return {}
        x = f"CAST({value.text} AS DOUBLE)"
        return {
            "scale": SqlAggregate(
                f"MAX(CASE WHEN NOT isnan({x}) "
                f"AND abs({x}) != CAST('Infinity' AS DOUBLE) "
                f"THEN abs({x}) END)"
            )
        }

    def count_where(self, predicate: str) -> str:
        """Counts true rows, returning zero on empty input."""
        return f"COUNT(CASE WHEN {predicate} THEN 1 END)"

    def aggregate(
        self, node: ir.Agg, value: SqlValue | None, prepared: Mapping[str, str]
    ) -> str:
        """Reduces values according to the IR's exact and approximate contracts.

        Args:
            node: Type-checked aggregation.
            value: Its row operand, absent for row count.
            prepared: Auxiliary projections, including a mean's scale.

        Returns:
            A scalar aggregate SQL expression.

        Raises:
            UnsupportedSqlError: If the aggregation is not implemented.
        """
        if isinstance(node, ir.RowCount):
            return "COUNT(*)"
        if value is None:
            raise UnsupportedSqlError("spark aggregation requires an operand")
        x = value.text
        match node:
            case ir.Count():
                return f"COUNT({x})"
            case ir.CountWhere():
                return self.count_where(x)
            case ir.NUnique():
                return f"COUNT(DISTINCT {x})"
            case ir.Minimum():
                return f"MIN({x})"
            case ir.Maximum():
                return f"MAX({x})"
            case ir.Mean():
                x = f"CAST({x} AS DOUBLE)"
                scale = prepared["scale"]
                positive = self.count_where(f"{x} = CAST('Infinity' AS DOUBLE)")
                negative = self.count_where(f"{x} = CAST('-Infinity' AS DOUBLE)")
                nan = "CAST('NaN' AS DOUBLE)"
                return (
                    f"CASE WHEN COUNT({x}) = 0 THEN NULL "
                    f"WHEN {self.count_where(f'isnan({x})')} > 0 THEN {nan} "
                    f"WHEN {positive} > 0 AND {negative} > 0 THEN {nan} "
                    f"WHEN {positive} > 0 THEN CAST('Infinity' AS DOUBLE) "
                    f"WHEN {negative} > 0 THEN CAST('-Infinity' AS DOUBLE) "
                    f"WHEN MAX({scale}) = 0 THEN 0D "
                    f"ELSE SUM(try_divide({x}, {scale})) / COUNT({x}) "
                    f"* MAX({scale}) END"
                )
        raise UnsupportedSqlError(
            f"spark does not support aggregation {type(node).__name__!r}"
        )


def _decimals(types: Sequence[pa.DataType]) -> list[pa.Decimal128Type]:
    """The decimal operand types, as type checking computed them."""
    return [cast(pa.Decimal128Type, t) for t in types]
