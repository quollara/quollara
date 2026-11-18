"""T-SQL translations preserving the supported portable scalar semantics."""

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

_UTF8 = "Latin1_General_100_BIN2_UTF8"


def _text_key(value: str) -> str:
    # Hex UTF-8 is injective, code-point ordered, and contains no padding spaces.
    # It preserves trailing spaces, NULs and supplementary Unicode characters in
    # equality, ordering, DISTINCT and window partitioning alike.
    return (
        f"CONVERT(varchar(max), CONVERT(varbinary(max), "
        f"CONVERT(varchar(max), {value} COLLATE {_UTF8})), 2) "
        "COLLATE Latin1_General_100_BIN2"
    )


def _operand(value: SqlValue) -> str:
    if pa.types.is_string(value.type):
        return _text_key(value.text)
    if pa.types.is_floating(value.type):
        return f"CAST({value.text} AS float(53))"
    if pa.types.is_boolean(value.type):
        return f"CAST({value.text} AS int)"
    return value.text


def _part(value: str, start: int, width: int) -> str:
    return f"SUBSTRING({value}, {start + 1}, {width})"


def _sql_text(text: str) -> str:
    return f"N'{text}'"


# LEN ignores trailing spaces, so a length is counted in bytes of UTF-16, and
# a binary collation makes LIKE compare characters as they are.
_DATES = dates.DateSql(
    length_is=lambda value, width: (
        f"DATALENGTH(CONVERT(nvarchar(max), {value})) = {2 * width}"
    ),
    shape=lambda value, layout: dates.like_shape(
        f"{value} COLLATE Latin1_General_100_BIN2",
        layout,
        lambda text, start, width: _part(value, start, width),
        lambda text: f"TRY_CAST({text} AS int)",
        _sql_text,
    ),
    part=_part,
    text=_sql_text,
    join=lambda parts: f"CONCAT({', '.join(parts)})",
    calendar=lambda iso: f"TRY_CONVERT(date, {iso}, 23) IS NOT NULL",
)


def _compare(op: ir.CompareOp, a: SqlValue, b: SqlValue) -> str:
    symbol = {"eq": "=", "ne": "<>", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}[op]
    return f"({_operand(a)} {symbol} {_operand(b)})"


_SIGN = {ir.Add: "+", ir.Sub: "-", ir.Mul: "*", ir.Div: "/"}


def _arithmetic(
    node: ir.Expr, texts: Sequence[str], bindings: typecheck.Bindings
) -> SqlValue:
    """Lowers arithmetic as the IR defines it, flagging the rows where it fails."""
    types = typecheck.arithmetic(node, bindings)
    dtype = types.result
    failures = arithmetic.failures(node, types, texts, "float(53)")
    if pa.types.is_integer(dtype):
        # decimal(38,0) holds every exact Int64 result, products included;
        # one that does not fit bigint converts to null and fails the row.
        x = [f"CAST({t} AS decimal(38,0))" for t in texts]
    elif pa.types.is_decimal(dtype):
        x = [
            f"CAST({text} AS decimal({t.precision},{t.scale}))"
            for text, t in zip(texts, _decimals(types.operands), strict=True)
        ]
    else:
        x = [f"CAST({t} AS float(53))" for t in texts]
    if isinstance(node, ir.Neg):
        computed = f"(-{x[0]})"
    elif isinstance(node, ir.Abs):
        computed = f"ABS({x[0]})"
    elif isinstance(node, ir.Div):
        # SQL Server raises on a zero divisor; the row fails there anyway.
        computed = f"({x[0]} / NULLIF({x[1]}, 0))"
    else:
        computed = f"({x[0]} {_SIGN[type(node)]} {x[1]})"
    if pa.types.is_integer(dtype):
        value = f"TRY_CONVERT(bigint, {computed})"
        present = " AND ".join(f"{t} IS NOT NULL" for t in texts)
        failures.append(f"({present} AND {value} IS NULL)")
    elif pa.types.is_decimal(dtype):
        value = f"CAST({computed} AS decimal({dtype.precision},{dtype.scale}))"
    else:
        value = computed
    return SqlValue(value, dtype, arithmetic.joined(failures))


class SQLServerDialect(SqlSyntax):
    """SQL Server 2019/2022 syntax without importing a database driver."""

    boolean_type = "bit"

    def quote(self, name: str) -> str:
        """Quote a literal identifier, including closing brackets."""
        return "[" + name.replace("]", "]]") + "]"

    def predicate(self, value: str) -> str:
        """Test a nullable scalar Boolean for truth."""
        return f"({value} = 1)"

    def boolean(self, predicate: str) -> str:
        """Project three-valued predicate results without losing unknowns."""
        return (
            f"CASE WHEN {predicate} THEN 1 WHEN NOT ({predicate}) THEN 0 ELSE NULL END"
        )

    def flag(self, predicate: str) -> str:
        """Project a predicate that is never null, naming it once.

        Naming it once keeps nested error flags linear in size: SQL Server
        expands every derived column where it is read.
        """
        return f"CASE WHEN {predicate} THEN 1 ELSE 0 END"

    def row_number(self, partition: str, order: Sequence[str]) -> str:
        """Numbers partition rows; T-SQL requires an order, if only nominal."""
        by = ", ".join(order) or "(SELECT NULL)"
        return f"ROW_NUMBER() OVER (PARTITION BY {partition} ORDER BY {by})"

    def literal(self, parameter: SqlParameter) -> str:
        """Cast bound Unicode transport to the exact supported logical type."""
        dtype = parameter.type
        if pa.types.is_boolean(dtype):
            kind = "bit"
        elif pa.types.is_integer(dtype):
            kind = "bigint"
        elif pa.types.is_floating(dtype):
            if not isinstance(parameter.value, float) or not math.isfinite(
                parameter.value
            ):
                raise UnsupportedSqlError(
                    "sqlserver cannot represent NaN or infinity literals"
                )
            kind = "float(53)"
        elif pa.types.is_decimal(dtype) and dtype.precision <= 38 and dtype.scale >= 0:
            kind = f"decimal({dtype.precision},{dtype.scale})"
        elif pa.types.is_string(dtype):
            try:
                str(parameter.value).encode("utf-16-le")
            except UnicodeEncodeError as exc:
                raise UnsupportedSqlError(
                    "sqlserver cannot represent invalid Unicode literals"
                ) from exc
            kind = "nvarchar(max)"
        elif pa.types.is_date(dtype):
            kind = "date"
        elif pa.types.is_timestamp(dtype) and dtype.tz is None:
            kind = "datetime2(6)"
        elif (
            pa.types.is_time(dtype) and getattr(parameter.value, "tzinfo", None) is None
        ):
            kind = "time(6)"
        else:
            raise UnsupportedSqlError(
                f"sqlserver cannot represent literal type {dtype} exactly"
            )
        return f"CAST(@_quollara_{parameter.name} AS {kind})"

    def expression(
        self, node: ir.Expr, operands: Sequence[SqlValue], bindings: typecheck.Bindings
    ) -> SqlValue:
        """Lower a supported expression with nulls distinct from errors."""
        texts = [v.text for v in operands]
        boolean, integer = pa.bool_(), pa.int64()
        predicate: str
        match node:
            case ir.IsNull():
                # SQL Server's float and real types cannot store NaN.
                predicate = f"{texts[0]} IS NULL"
            case ir.Not():
                predicate = f"NOT ({self.predicate(texts[0])})"
            case ir.And() | ir.Or():
                op = "AND" if isinstance(node, ir.And) else "OR"
                predicate = (
                    f"{self.predicate(texts[0])} {op} {self.predicate(texts[1])}"
                )
            case ir.Compare(op):
                predicate = _compare(op, operands[0], operands[1])
            case ir.Between():
                low = _compare(ir.CompareOp.GE, operands[0], operands[1])
                high = _compare(ir.CompareOp.LE, operands[0], operands[2])
                predicate = f"{low} AND {high}"
            case ir.IsIn():
                predicate = (
                    " OR ".join(
                        _compare(ir.CompareOp.EQ, operands[0], o) for o in operands[1:]
                    )
                    or "1=0"
                )
                return SqlValue(
                    f"CASE WHEN {texts[0]} IS NULL THEN NULL "
                    f"ELSE {self.boolean(predicate)} END",
                    boolean,
                )
            case ir.Near():
                # SQL Server's floats hold no NaN or infinity.
                a, b = (_operand(v) for v in operands[:2])
                sized = rounding.sizes([_operand(v) for v in operands[2:]])
                allowed = (
                    f"{rounding.double(node.tolerance, 'float(53)')} + "
                    f"({sized} * {rounding.double(node.factor, 'float(53)')})"
                )
                predicate = f"({a} = {b}) OR ABS({a} - {b}) <= {allowed}"
            case ir.StrLen():
                return SqlValue(
                    f"CAST(LEN(CONVERT(nvarchar(max), {texts[0]}) "
                    "COLLATE Latin1_General_100_CI_AS_SC + N'#') - 1 AS bigint)",
                    integer,
                )
            case ir.IsValidDate():
                a = texts[0]
                predicate = dates.written_as(a, node.layout, _DATES)
                return SqlValue(
                    f"CASE WHEN {a} IS NULL THEN NULL "
                    f"ELSE {self.boolean(predicate)} END",
                    boolean,
                )
            case ir.CountTrue():
                count = (
                    " + ".join(
                        f"CASE WHEN {self.predicate(t)} THEN CAST(1 AS bigint) "
                        f"ELSE CAST(0 AS bigint) END"
                        for t in texts
                    )
                    or "CAST(0 AS bigint)"
                )
                return SqlValue(count, integer)
            case ir.IsDuplicated():
                keys = ", ".join(_operand(v) for v in operands)
                missing = " OR ".join(f"{t} IS NULL" for t in texts)
                return SqlValue(
                    f"CASE WHEN {missing} THEN NULL WHEN COUNT_BIG(*) "
                    f"OVER (PARTITION BY {keys}) > 1 THEN 1 ELSE 0 END",
                    boolean,
                )
            case ir.Add() | ir.Sub() | ir.Mul() | ir.Div() | ir.Neg() | ir.Abs():
                return _arithmetic(node, texts, bindings)
            case _:
                raise UnsupportedSqlError(
                    f"sqlserver does not support IR node "
                    f"{type(node).__name__!r} on SQL Server 2019/2022"
                )
        return SqlValue(self.boolean(predicate), boolean)

    def prepare(
        self, node: ir.Agg, value: SqlValue
    ) -> Mapping[str, str | SqlAggregate]:
        """Prepare a scale that avoids overflow in finite floating means."""
        if isinstance(node, ir.Mean):
            return {"scale": SqlAggregate(f"MAX(ABS(CAST({value.text} AS float(53))))")}
        if isinstance(node, (ir.Minimum, ir.Maximum)) and pa.types.is_string(
            value.type
        ):
            direction = "ASC" if isinstance(node, ir.Minimum) else "DESC"
            return {
                "extreme": f"FIRST_VALUE({value.text}) OVER (ORDER BY "
                f"CASE WHEN {value.text} IS NULL THEN 1 ELSE 0 END, "
                f"{_text_key(value.text)} {direction} "
                "ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)"
            }
        return {}

    def count_where(self, predicate: str) -> str:
        """Count true predicates with Int64 cardinality and empty identity zero."""
        predicate = "1=0" if predicate == "FALSE" else predicate
        return f"COUNT_BIG(CASE WHEN {predicate} THEN 1 END)"

    def aggregate(
        self, node: ir.Agg, value: SqlValue | None, prepared: Mapping[str, str]
    ) -> str:
        """Reduce values while preserving supported exact operations."""
        if isinstance(node, ir.RowCount):
            return "COUNT_BIG(*)"
        if value is None:
            raise UnsupportedSqlError(
                f"sqlserver cannot aggregate {type(node).__name__}"
            )
        x = _operand(value)
        match node:
            case ir.Count():
                return f"COUNT_BIG({value.text})"
            case ir.CountWhere():
                return self.count_where(self.predicate(value.text))
            case ir.NUnique():
                return f"COUNT_BIG(DISTINCT {x})"
            case ir.Minimum() | ir.Maximum():
                op = "MIN" if isinstance(node, ir.Minimum) else "MAX"
                result = f"{op}({x})"
                if pa.types.is_string(value.type):
                    result = f"MIN({prepared['extreme']})"
                if pa.types.is_boolean(value.type):
                    result = f"CAST({result} AS bit)"
                return result
            case ir.Mean():
                scale = prepared["scale"]
                return (
                    f"CASE WHEN COUNT_BIG({x}) = 0 THEN NULL "
                    f"WHEN MAX({scale}) = 0 THEN CAST(0 AS float(53)) ELSE "
                    f"(SUM(CAST({x} AS float(53)) / NULLIF({scale}, 0)) / "
                    f"COUNT_BIG({x})) * MAX({scale}) END"
                )
        raise UnsupportedSqlError(
            f"sqlserver does not support aggregation {type(node).__name__!r}"
        )


def _decimals(types: Sequence[pa.DataType]) -> list[pa.Decimal128Type]:
    """The decimal operand types, as type checking computed them."""
    return [cast(pa.Decimal128Type, t) for t in types]
