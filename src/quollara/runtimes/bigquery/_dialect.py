"""GoogleSQL translations preserving Quollara's expression semantics."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, time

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
from quollara.runtimes._sql.patterns import RE2_FLAVOUR, translated


def _string(value: SqlValue) -> str:
    return (
        f"COLLATE({value.text}, '')" if pa.types.is_string(value.type) else value.text
    )


_DATES = dates.DateSql(
    length_is=lambda value, width: f"CHAR_LENGTH({value}) = {width}",
    shape=lambda value, layout: f"REGEXP_CONTAINS({value}, r'{layout.pattern}')",
    part=lambda value, start, width: f"SUBSTR({value}, {start + 1}, {width})",
    text=lambda text: f"'{text}'",
    join=lambda parts: f"CONCAT({', '.join(parts)})",
    calendar=lambda iso: f"SAFE.PARSE_DATE('%Y-%m-%d', {iso}) IS NOT NULL",
)


def _compare(op: ir.CompareOp, a: SqlValue, b: SqlValue) -> str:
    left, right = _string(a), _string(b)
    symbol = {
        ir.CompareOp.EQ: "=",
        ir.CompareOp.NE: "!=",
        ir.CompareOp.LT: "<",
        ir.CompareOp.LE: "<=",
        ir.CompareOp.GT: ">",
        ir.CompareOp.GE: ">=",
    }[op]
    if not (pa.types.is_floating(a.type) or pa.types.is_floating(b.type)):
        return f"({left} {symbol} {right})"
    nan_a, nan_b = f"IS_NAN({left})", f"IS_NAN({right})"
    nan_result = {
        ir.CompareOp.EQ: nan_b,
        ir.CompareOp.NE: f"NOT {nan_b}",
        ir.CompareOp.LT: "FALSE",
        ir.CompareOp.LE: nan_b,
        ir.CompareOp.GT: f"NOT {nan_b}",
        ir.CompareOp.GE: "TRUE",
    }[op]
    right_nan = (
        "TRUE" if op in (ir.CompareOp.NE, ir.CompareOp.LT, ir.CompareOp.LE) else "FALSE"
    )
    return (
        f"CASE WHEN {left} IS NULL OR {right} IS NULL THEN NULL "
        f"WHEN {nan_a} THEN {nan_result} WHEN {nan_b} THEN {right_nan} "
        f"ELSE {left} {symbol} {right} END"
    )


_SAFE = {
    ir.Add: "SAFE_ADD",
    ir.Sub: "SAFE_SUBTRACT",
    ir.Mul: "SAFE_MULTIPLY",
}


class BigQueryDialect(SqlSyntax):
    """GoogleSQL rendering, independent of the Google client library."""

    boolean_type = "BOOL"

    def quote(self, name: str) -> str:
        """Quotes an identifier without treating punctuation as SQL."""
        return "`" + name.replace("\\", "\\\\").replace("`", "\\`") + "`"

    def literal(self, parameter: SqlParameter) -> str:
        """Validates exact transport ranges and returns a typed placeholder."""
        dtype = parameter.type
        if (
            isinstance(parameter.value, time)
            and parameter.value.utcoffset() is not None
        ):
            raise UnsupportedSqlError("bigquery TIME literals cannot have a UTC offset")
        if (
            isinstance(parameter.value, datetime)
            and parameter.value.utcoffset() is not None
        ):
            try:
                parameter.value.astimezone(UTC)
            except (ValueError, OverflowError) as exc:
                raise UnsupportedSqlError(
                    "bigquery cannot represent this timestamp in UTC"
                ) from exc
        if pa.types.is_decimal(dtype) and (
            dtype.scale < 0 or dtype.scale > 38 or dtype.precision - dtype.scale > 38
        ):
            raise UnsupportedSqlError(
                "bigquery cannot represent this decimal literal exactly"
            )
        if pa.types.is_duration(dtype):
            raise UnsupportedSqlError("bigquery has no portable duration type")
        return f"@{parameter.name}"

    def elements(self, array: str, name: str) -> str:
        """Expands actual array elements; empty and null arrays yield no rows."""
        return f"UNNEST({array}) AS {self.quote(name)}"

    def list_reduce(self, node: ir.ListAll | ir.ListAny, predicate: str) -> str:
        """Preserves unknowns and the IR's identities for empty arrays."""
        decisive = "FALSE" if isinstance(node, ir.ListAll) else "TRUE"
        identity = "TRUE" if isinstance(node, ir.ListAll) else "FALSE"
        return (
            f"CASE WHEN COUNTIF({predicate} IS {decisive}) > 0 THEN {decisive} "
            f"WHEN COUNTIF({predicate} IS NULL) > 0 THEN NULL ELSE {identity} END"
        )

    def expression(
        self, node: ir.Expr, operands: Sequence[SqlValue], bindings: typecheck.Bindings
    ) -> SqlValue:
        """Lowers a type-checked row expression into SQL and an error flag."""
        boolean, integer = pa.bool_(), pa.int64()
        texts = [operand.text for operand in operands]
        match node:
            case ir.Field():
                dtype = typecheck.access_field(node, bindings).type
                return SqlValue(f"({texts[0]}).{self.quote(node.name)}", dtype)
            case ir.ListLen():
                return SqlValue(f"ARRAY_LENGTH({texts[0]})", integer)
            case ir.ListGet():
                offset = str(node.index)
                if node.index < 0:
                    offset = f"ARRAY_LENGTH({texts[0]}) + ({offset})"
                dtype = typecheck.access_field(node, bindings).type
                return SqlValue(f"{texts[0]}[SAFE_OFFSET({offset})]", dtype)
            case ir.IsNull():
                if node.nan_is_missing and pa.types.is_floating(operands[0].type):
                    return SqlValue(
                        f"(({texts[0]}) IS NULL OR IS_NAN({texts[0]}))", boolean
                    )
                return SqlValue(f"{texts[0]} IS NULL", boolean)
            case ir.Not():
                return SqlValue(f"NOT {texts[0]}", boolean)
            case ir.And() | ir.Or():
                op = "AND" if isinstance(node, ir.And) else "OR"
                return SqlValue(f"({texts[0]} {op} {texts[1]})", boolean)
            case ir.Compare(op):
                return SqlValue(_compare(op, operands[0], operands[1]), boolean)
            case ir.Near():
                a, b = texts[:2]
                equal = _compare(ir.CompareOp.EQ, operands[0], operands[1])
                # BigQuery raises on Float64 overflow; SAFE_ADD gives NULL.
                sized = rounding.sizes(texts[2:], lambda x, y: f"SAFE_ADD({x}, {y})")
                tolerance = rounding.double(node.tolerance, "FLOAT64")
                factor = rounding.double(node.factor, "FLOAT64")
                limit = rounding.finite_limit("FLOAT64")
                return SqlValue(
                    f"CASE WHEN {a} IS NULL OR {b} IS NULL THEN NULL "
                    f"WHEN ({equal}) THEN TRUE "
                    f"WHEN IS_NAN({a}) OR IS_NAN({b}) THEN FALSE "
                    f"WHEN SAFE_SUBTRACT({a}, {b}) IS NULL THEN FALSE "
                    f"WHEN NOT COALESCE({sized} <= {limit}, FALSE) THEN FALSE "
                    f"ELSE COALESCE(ABS(SAFE_SUBTRACT({a}, {b})) <= "
                    f"SAFE_ADD({tolerance}, ({sized} * {factor})), TRUE) END",
                    boolean,
                )
            case ir.IsIn():
                comparisons = [
                    _compare(ir.CompareOp.EQ, operands[0], other)
                    for other in operands[1:]
                ]
                joined = " OR ".join(f"({c})" for c in comparisons) or "FALSE"
                return SqlValue(
                    f"CASE WHEN {texts[0]} IS NULL THEN NULL ELSE {joined} END", boolean
                )
            case ir.Between():
                low = _compare(ir.CompareOp.GE, operands[0], operands[1])
                high = _compare(ir.CompareOp.LE, operands[0], operands[2])
                return SqlValue(f"({low}) AND ({high})", boolean)
            case ir.RegexMatch():
                # The IR's meaning in RE2, as hex text: no SQL string escapes.
                encoded = translated(RE2_FLAVOUR, node.pattern).text.encode().hex()
                pattern = f"SAFE_CONVERT_BYTES_TO_STRING(FROM_HEX('{encoded}'))"
                return SqlValue(
                    f"REGEXP_CONTAINS({_string(operands[0])}, {pattern})", boolean
                )
            case ir.StrLen():
                return SqlValue(f"LENGTH({_string(operands[0])})", integer)
            case ir.IsValidDate():
                a = _string(operands[0])
                written = dates.written_as(a, node.layout, _DATES)
                return SqlValue(
                    f"CASE WHEN {a} IS NULL THEN NULL ELSE {written} END", boolean
                )
            case ir.Add() | ir.Sub() | ir.Mul() | ir.Div() | ir.Neg() | ir.Abs():
                return self._arithmetic(node, operands, bindings)
            case ir.CountTrue():
                count = " + ".join(f"IF({text}, 1, 0)" for text in texts) or "0"
                return SqlValue(count, integer)
            case ir.IsDuplicated():
                keys = []
                for operand in operands:
                    key = _string(operand)
                    if pa.types.is_floating(operand.type):
                        # Seventeen significant decimal digits uniquely encode
                        # finite binary64 values; normalize equal special cases.
                        key = (
                            f"CASE WHEN IS_NAN({key}) THEN 'NaN' WHEN {key} = 0 "
                            f"THEN '0' ELSE FORMAT('%.17g', {key}) END"
                        )
                    keys.append(key)
                missing = " OR ".join(f"{text} IS NULL" for text in texts)
                return SqlValue(
                    f"CASE WHEN {missing} THEN NULL ELSE "
                    f"COUNT(*) OVER (PARTITION BY {', '.join(keys)}) > 1 END",
                    boolean,
                )
        raise UnsupportedSqlError(
            f"bigquery does not support IR node {type(node).__name__!r}"
        )

    def _arithmetic(
        self, node: ir.Expr, values: Sequence[SqlValue], bindings: typecheck.Bindings
    ) -> SqlValue:
        types = typecheck.arithmetic(node, bindings)
        dtype = types.result
        texts = [v.text for v in values]
        failures = arithmetic.failures(node, types, texts, "FLOAT64")
        if pa.types.is_floating(dtype):
            x = [f"CAST({t} AS FLOAT64)" for t in texts]
            if isinstance(node, ir.Neg):
                return SqlValue(f"(-{x[0]})", dtype, arithmetic.joined(failures))
            if isinstance(node, ir.Abs):
                return SqlValue(f"ABS({x[0]})", dtype, arithmetic.joined(failures))
            if isinstance(node, ir.Div):
                # SAFE_DIVIDE is null for a zero divisor, where the row fails.
                safe = f"SAFE_DIVIDE({x[0]}, {x[1]})"
            else:
                safe = f"{_SAFE[type(node)]}({x[0]}, {x[1]})"
            # BigQuery reports Float64 overflow as an error; IEEE 754 gives
            # an infinity, with the sign the exact result would have.
            if isinstance(node, (ir.Add, ir.Sub)):
                positive = (
                    f"{x[0]} > 0" if isinstance(node, ir.Add) else f"{x[0]} > {x[1]}"
                )
            else:
                positive = f"({x[0]} > 0) = ({x[1]} > 0)"
            overflow = (
                f"IF({positive}, CAST('inf' AS FLOAT64), CAST('-inf' AS FLOAT64))"
            )
            zero = f"{x[1]} = 0" if isinstance(node, ir.Div) else "FALSE"
            value = (
                f"CASE WHEN {texts[0]} IS NULL OR {texts[-1]} IS NULL THEN NULL "
                f"WHEN {zero} THEN NULL "
                f"WHEN {safe} IS NULL THEN {overflow} ELSE {safe} END"
            )
            return SqlValue(value, dtype, arithmetic.joined(failures))
        if pa.types.is_integer(dtype):
            x = list(texts)
            cast_to = "INT64"
        else:
            # BIGNUMERIC holds every permitted decimal128 result exactly,
            # including scales beyond NUMERIC's nine fractional digits.
            x = [f"CAST({t} AS BIGNUMERIC)" for t in texts]
            cast_to = None
        if isinstance(node, ir.Neg):
            safe = f"SAFE_NEGATE({x[0]})"
        elif isinstance(node, ir.Abs):
            # ABS raises on the one Int64 with no absolute value.
            safe = (
                f"IF({x[0]} = {-(2**63)}, NULL, ABS({x[0]}))"
                if cast_to
                else f"ABS({x[0]})"
            )
        else:
            safe = f"{_SAFE[type(node)]}({x[0]}, {x[1]})"
        present = " AND ".join(f"{t} IS NOT NULL" for t in texts)
        failures.append(f"({present} AND {safe} IS NULL)")
        return SqlValue(safe, dtype, arithmetic.joined(failures))

    def prepare(
        self, node: ir.Agg, value: SqlValue
    ) -> Mapping[str, str | SqlAggregate]:
        """Prepares a floating mean's scale as one distributed aggregate."""
        if isinstance(node, ir.Mean):
            x = f"CAST({value.text} AS FLOAT64)"
            return {
                "scale": SqlAggregate(
                    f"MAX(IF(IS_NAN({x}) OR IS_INF({x}), NULL, ABS({x})))"
                )
            }
        return {}

    def count_where(self, predicate: str) -> str:
        """Counts only true values, including on an empty relation."""
        return f"COUNTIF({predicate})"

    def aggregate(
        self, node: ir.Agg, value: SqlValue | None, prepared: Mapping[str, str]
    ) -> str:
        """Lowers aggregations with exact counts and the IR's numeric contract."""
        if isinstance(node, ir.RowCount):
            return "COUNT(*)"
        if value is None:
            raise UnsupportedSqlError(
                f"bigquery does not support aggregation {type(node).__name__!r}"
            )
        x = _string(value)
        match node:
            case ir.Count():
                return f"COUNT({x})"
            case ir.CountWhere():
                return self.count_where(x)
            case ir.NUnique():
                return f"COUNT(DISTINCT {x})"
            case ir.Minimum():
                if pa.types.is_floating(value.type):
                    return (
                        f"CASE WHEN COUNTIF({x} IS NOT NULL AND NOT IS_NAN({x})) > 0 "
                        f"THEN MIN(IF(IS_NAN({x}), NULL, {x})) "
                        f"WHEN COUNTIF(IS_NAN({x})) > 0 THEN CAST('NaN' AS FLOAT64) "
                        "ELSE NULL END"
                    )
                return f"MIN({x})"
            case ir.Maximum():
                return f"MAX({x})"
            case ir.Mean():
                x = f"CAST({x} AS FLOAT64)"
                scale = prepared["scale"]
                return (
                    f"CASE WHEN COUNT({x}) = 0 THEN NULL "
                    f"WHEN COUNTIF(IS_NAN({x})) > 0 THEN CAST('NaN' AS FLOAT64) "
                    f"WHEN COUNTIF({x} = CAST('inf' AS FLOAT64)) > 0 "
                    f"AND COUNTIF({x} = CAST('-inf' AS FLOAT64)) > 0 "
                    "THEN CAST('NaN' AS FLOAT64) "
                    f"WHEN COUNTIF({x} = CAST('inf' AS FLOAT64)) > 0 "
                    "THEN CAST('inf' AS FLOAT64) "
                    f"WHEN COUNTIF({x} = CAST('-inf' AS FLOAT64)) > 0 "
                    "THEN CAST('-inf' AS FLOAT64) "
                    f"WHEN MAX({scale}) = 0 THEN 0.0 "
                    f"ELSE SUM(IEEE_DIVIDE({x}, {scale})) / COUNT({x}) "
                    f"* MAX({scale}) END"
                )
        raise UnsupportedSqlError(
            f"bigquery does not support aggregation {type(node).__name__!r}"
        )
