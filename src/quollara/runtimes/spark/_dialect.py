"""Spark SQL implementations of the portable expression semantics."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import pyarrow as pa

from quollara.core import ir, typecheck
from quollara.core.sql import (
    SqlAggregate,
    SqlParameter,
    SqlSyntax,
    SqlValue,
    UnsupportedSqlError,
)


def _numeric(value: SqlValue) -> str:
    return (
        f"CAST({value.text} AS DOUBLE)"
        if pa.types.is_floating(value.type)
        else value.text
    )


def _compare(op: ir.CompareOp, a: SqlValue, b: SqlValue) -> str:
    symbol = {"eq": "=", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
    return f"({_numeric(a)} {symbol[op]} {_numeric(b)})"


def _java_pattern(pattern: str) -> str:
    # Java's default line terminators differ from the IR's newline-only
    # semantics. UNIX_LINES also makes scoped multiline flags agree. Named
    # captures are irrelevant without backreferences, and Java's group-name
    # restrictions differ from Python's. Preserve escapes and character classes.
    out, index, in_class = ["(?d)"], 0, False
    multiline = False
    groups: list[bool] = []
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            escaped = pattern[index + 1 : index + 2]
            if escaped == "U":
                out.append(r"\x{" + pattern[index + 2 : index + 10] + "}")
                index += 10
                continue
            out.append(r"\x0b" if escaped == "v" else pattern[index : index + 2])
            index += 2
            continue
        if in_class:
            in_class = char != "]"
        elif char == "[":
            end = index + 1
            end += pattern.startswith("^", end)
            end += pattern.startswith("]", end)
            out.append(pattern[index:end])
            index, in_class = end, True
            continue
        elif char == "(":
            if pattern.startswith("(?P<", index):
                groups.append(multiline)
                index = pattern.index(">", index) + 1
                out.append("(?:")
                continue
            flags = re.match(r"\(\?([ms]*)(?:-([ms]+))?([:)])", pattern[index:])
            if flags:
                if flags[3] == ":":
                    groups.append(multiline)
                if "m" in flags[1]:
                    multiline = True
                if "m" in (flags[2] or ""):
                    multiline = False
                out.append(flags[0])
                index += len(flags[0])
                continue
            groups.append(multiline)
        elif char == ")":
            multiline = groups.pop()
        elif char == "^":
            # Java's multiline ^ omits the empty line after a final newline.
            char = r"(?:\A|(?<=\n))" if multiline else r"\A"
        elif char == "$":
            char = r"(?:\z|(?=\n))" if multiline else r"\z"
        out.append(char)
        index += 1
    return "".join(out)


class SparkDialect(SqlSyntax):
    """Spark 4.0 SQL, with no Spark imports or application configuration."""

    def quote(self, name: str) -> str:
        """Quotes a literal identifier, including dots and backticks."""
        return "`" + name.replace("`", "``") + "`"

    def table(self, path: tuple[str, ...]) -> str:
        """Quotes each component of a relation's name."""
        return ".".join(self.quote(part) for part in path)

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
        self, node: ir.Expr, operands: Sequence[SqlValue], schema: pa.Schema
    ) -> SqlValue:
        """Lowers a type-checked row expression, preserving arithmetic errors.

        Args:
            node: Expression whose children have already been lowered.
            operands: Child values and their exact types.
            schema: Declared source schema used to resolve arithmetic types.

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
                    typecheck.access_field(node, schema).type,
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
                    typecheck.access_field(node, schema).type,
                )
            case ir.IsNull():
                return SqlValue(f"({texts[0]}) IS NULL", boolean)
            case ir.Not():
                return SqlValue(f"NOT ({texts[0]})", boolean)
            case ir.And() | ir.Or():
                operator = "AND" if isinstance(node, ir.And) else "OR"
                return SqlValue(f"({texts[0]}) {operator} ({texts[1]})", boolean)
            case ir.Compare(op):
                return SqlValue(_compare(op, operands[0], operands[1]), boolean)
            case ir.Near():
                a, b = map(_numeric, operands)
                return SqlValue(
                    f"(({a} = {b}) OR abs({a} - {b}) <= {float(node.within)!r})",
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
                encoded = _java_pattern(node.pattern).encode("utf-8").hex()
                pattern = f"decode(unhex('{encoded}'), 'UTF-8')"
                return SqlValue(f"regexp_like({texts[0]}, {pattern})", boolean)
            case ir.StrLen():
                return SqlValue(f"CAST(length({texts[0]}) AS BIGINT)", integer)
            case ir.IsValidDate():
                a = texts[0]
                return SqlValue(
                    f"CASE WHEN {a} IS NULL THEN NULL ELSE "
                    f"length({a}) = 10 AND "
                    f"{a} RLIKE '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$' "
                    f"AND substring({a}, 1, 4) != '0000' "
                    f"AND try_cast({a} AS DATE) IS NOT NULL END",
                    boolean,
                )
            case ir.Add():
                dtype = typecheck.addition_type(node, schema)
                a, b = texts
                if pa.types.is_floating(dtype):
                    return SqlValue(f"CAST({a} AS DOUBLE) + CAST({b} AS DOUBLE)", dtype)
                if pa.types.is_integer(dtype):
                    a, b = f"CAST({a} AS BIGINT)", f"CAST({b} AS BIGINT)"
                value = f"try_add({a}, {b})"
                return SqlValue(
                    value,
                    dtype,
                    f"{a} IS NOT NULL AND {b} IS NOT NULL AND {value} IS NULL",
                )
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
