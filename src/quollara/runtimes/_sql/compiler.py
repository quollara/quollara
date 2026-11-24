"""Staged, parameterized SQL from type-checked IR, shared by the SQL runtimes.

The compiler builds ordered projections so window-dependent row expressions
can be nested and aggregated. Projections of the same depth share a stage, so
a query's depth follows its deepest expression, not its number of expressions.
A dialect defines operations' exact semantics; the compiler carries per-row
error flags independently of nullable values.

A scope is a mask over the whole table, not a filter: aggregates read only
the rows it selects, and windows group only those rows. So one query computes
every key, whatever its scope, and failing rows need no row identity. A row
the scope fails on is left out, as one where it is false.

A suite's ``where=`` condition is not a scope: the source applies it as it
reads, so the source's read holds only the rows it selects.
"""

from __future__ import annotations

from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import pyarrow as pa

from quollara.core import arrow, ir, typecheck
from quollara.core.errors import ErrorType, QuollaraError
from quollara.core.sql import SqlParameter, SqlQuery, unused_identifier


class UnsupportedSqlError(QuollaraError):
    """An expression cannot be represented faithfully by a SQL dialect."""

    error_type = ErrorType.NOT_SUPPORTED


@dataclass(frozen=True)
class SqlValue:
    """A row value, its error flag, and its exact logical type.

    ``error`` is non-null boolean SQL. Missing values remain distinct from
    arithmetic failure; parents carry child errors even through Boolean logic.
    """

    text: str
    type: pa.DataType
    error: str = "FALSE"


@dataclass(frozen=True)
class SqlAggregate:
    """An auxiliary aggregate broadcast back to the current relation's rows.

    Unlike an unpartitioned window, a scalar aggregate permits distributed
    partial aggregation without gathering the input rows on one worker.
    """

    text: str


class SqlSyntax:
    """Standard Boolean and row-selection syntax, overridable by a dialect."""

    boolean_type = "BOOLEAN"
    """The type that gives untyped values a Boolean type in conditions."""

    def predicate(self, value: str) -> str:
        """Tests a nullable Boolean value for truth."""
        return f"{value} IS TRUE"

    def boolean(self, predicate: str) -> str:
        """Makes a predicate usable as a projected Boolean value."""
        return predicate

    def flag(self, predicate: str) -> str:
        """Makes a predicate that is never null, such as an error flag, a value."""
        return self.boolean(predicate)

    def row_number(self, partition: str, order: Sequence[str]) -> str:
        """Numbers the rows of each partition, in read order if there is one."""
        by = f" ORDER BY {', '.join(order)}" if order else ""
        return f"ROW_NUMBER() OVER (PARTITION BY {partition}{by})"


class SqlDialect(Protocol):
    """Engine-specific SQL with the IR's semantics."""

    @property
    def boolean_type(self) -> str:
        """The type that gives untyped values a Boolean type in conditions."""
        ...

    def quote(self, name: str) -> str:
        """Quotes one identifier, including punctuation or reserved words."""
        ...

    def literal(self, parameter: SqlParameter) -> str:
        """Returns the placeholder for a typed parameter."""
        ...

    def expression(
        self,
        node: ir.Expr,
        operands: Sequence[SqlValue],
        bindings: typecheck.Bindings,
    ) -> SqlValue:
        """Lowers an expression whose operands are already projected columns.

        ``bindings`` give the declared types of the columns and of any
        enclosing list elements, for the type rules.
        """
        ...

    def prepare(
        self, node: ir.Agg, value: SqlValue
    ) -> Mapping[str, str | SqlAggregate]:
        """Returns auxiliary row projections needed before aggregation."""
        ...

    def aggregate(
        self, node: ir.Agg, value: SqlValue | None, prepared: Mapping[str, str]
    ) -> str:
        """Reduces row values to a scalar with the IR's semantics."""
        ...

    def count_where(self, predicate: str) -> str:
        """Counts true rows, returning zero on empty input."""
        ...

    def predicate(self, value: str) -> str:
        """Tests a nullable Boolean value for truth."""
        ...

    def boolean(self, predicate: str) -> str:
        """Makes a predicate usable as a projected Boolean value."""
        ...

    def flag(self, predicate: str) -> str:
        """Makes a predicate that is never null, such as an error flag, a value."""
        ...

    def row_number(self, partition: str, order: Sequence[str]) -> str:
        """Numbers the rows of each partition, in read order if there is one."""
        ...


@runtime_checkable
class SqlSubqueryLists(Protocol):
    """A dialect reducing list predicates through correlated subqueries."""

    def elements(self, array: str, name: str) -> str:
        """Returns a FROM relation exposing one column per actual list element."""
        ...

    def list_reduce(self, node: ir.ListAll | ir.ListAny, predicate: str) -> str:
        """Reduces Boolean elements with Kleene logic and empty identities."""
        ...


@runtime_checkable
class SqlLambdaLists(Protocol):
    """A dialect reducing list predicates with native higher-order functions."""

    def list_lambda(
        self, node: ir.ListAll | ir.ListAny, array: SqlValue, name: str, body: SqlValue
    ) -> SqlValue:
        """Binds ``name`` to actual elements, preserving nulls and body errors."""
        ...


class SqlCompiler:
    """Builds staged, parameterized queries from type-checked IR.

    Each public method starts a new query over the source's stable read. A
    scope is evaluated on the whole table, then masks the keys it applies to.
    Callers validate a scope's errors separately.
    """

    def __init__(
        self,
        dialect: SqlDialect,
        schema: pa.Schema,
        source: SqlQuery,
        order: Sequence[str] = (),
        *,
        invalid: Mapping[str, str] | None = None,
    ) -> None:
        """Binds query construction to a dialect and declared relation schema.

        Args:
            dialect: Backend's semantic SQL implementation.
            schema: Declared source types used by core type checking.
            source: The stable read as a ``FROM`` item, with its parameters.
            order: Columns that order rows for evidence, possibly none.
            invalid: For each column whose values can be invalid, a SQL
                condition, never null, true where its value is: reading it
                fails there.
        """
        self.dialect = dialect
        self.schema = schema
        # A predicate body's compiler binds its list's elements too.
        self.bindings = typecheck.Bindings(schema)
        self.source = source
        self.order = tuple(order)
        self.invalid = dict(invalid or {})
        # A stage is fixed SQL, or the columns projected from the stage before.
        self._ctes: list[str | list[str]] = []
        self._stages: dict[str, int] = {}
        self._parameters: list[SqlParameter] = []
        # A node depends on a scope only through windows, so the scope is part
        # of the key only for nodes containing one.
        self._cache: dict[tuple[ir.Expr, ir.Expr | None], SqlValue] = {}
        self._windows: dict[ir.Expr, bool] = {}
        self._scope: tuple[ir.Expr, SqlValue] | None = None
        self._names: list[str] = []
        self._broadcasts: list[str] = []
        self._inline = False
        self._elements: tuple[SqlValue, ...] = ()
        self._prefix = "p"

    @classmethod
    def condition(
        cls, dialect: SqlDialect, schema: pa.Schema, node: ir.Expr
    ) -> SqlQuery:
        """Returns a row condition as one SQL predicate, for a ``WHERE`` clause.

        It reads only the declared columns of the row it tests, so a source
        can apply it to its own read. Its parameters are named ``w0``,
        ``w1``, and so on, unlike any query's.

        Args:
            dialect: Backend's semantic SQL implementation.
            schema: Declared source types.
            node: A type-checked, resolved Boolean condition.

        Raises:
            UnsupportedSqlError: If the condition compares rows with each
                other, can fail on a row, or has no faithful lowering.
        """
        if any(isinstance(child, ir.IsDuplicated) for child in ir.walk(node)):
            raise UnsupportedSqlError("a row condition cannot compare rows")
        compiler = cls(dialect, schema, SqlQuery(""))
        compiler._inline = True
        compiler._prefix = "w"
        compiler._names = list(schema.names)
        value = compiler._condition(compiler._lower(node))
        if value.error != "FALSE":
            raise UnsupportedSqlError("a row condition cannot fail on a row")
        # Inline text is an expression, not a column, so it is parenthesized
        # before the test for truth: NOT x IS TRUE would test x alone.
        predicate = dialect.predicate(f"({value.text})")
        return SqlQuery(predicate, tuple(compiler._parameters))

    def metric(self, node: ir.Agg, scope: ir.Expr | None = None) -> SqlQuery:
        """Returns a scalar ``value`` and count of row ``errors``.

        Args:
            node: Type-checked aggregation.
            scope: Optional, separately validated subset condition.

        Raises:
            UnsupportedSqlError: If a node or literal has no faithful lowering.
        """
        self._start()
        result, error = self._aggregation(node, scope)
        self._apply_broadcasts()
        return self._finish(
            f"SELECT {result} AS value, "
            f"{self.dialect.count_where(error)} AS errors FROM {self._last}"
        )

    def metrics(self, nodes: Sequence[tuple[ir.Agg, ir.Expr | None]]) -> SqlQuery:
        """Computes metrics in one query, as ``value_i`` and ``errors_i``.

        Args:
            nodes: Nonempty sequence of separately supported aggregations,
                each with its separately validated scope, or None.

        Raises:
            ValueError: If no metrics were supplied.
            UnsupportedSqlError: If a node has no faithful lowering.
        """
        if not nodes:
            raise ValueError("a SQL metric batch must not be empty")
        self._start()
        columns = []
        for index, (node, scope) in enumerate(nodes):
            result, error = self._aggregation(node, scope)
            columns.extend(
                [
                    # Quoted, so an engine that folds names keeps them.
                    f"{result} AS {self.dialect.quote(f'value_{index}')}",
                    f"{self.dialect.count_where(error)} AS "
                    f"{self.dialect.quote(f'errors_{index}')}",
                ]
            )
        self._apply_broadcasts()
        return self._finish(f"SELECT {', '.join(columns)} FROM {self._last}")

    def _aggregation(self, node: ir.Agg, scope: ir.Expr | None) -> tuple[str, str]:
        mask = self._mask(scope)
        children = [n for n in self._children(node) if isinstance(n, ir.Expr)]
        with self._within(scope, mask):
            value = self._lower(children[0]) if children else None
        if mask is not None and value is None:
            # A row count under a scope counts the rows the scope selects.
            return self.dialect.count_where(self.dialect.predicate(mask.text)), "FALSE"
        if value is not None and isinstance(node, ir.CountWhere):
            value = self._condition(value)
        if mask is not None and value is not None:
            # Aggregates ignore missing values, so masking the input leaves
            # exactly the rows the scope selects.
            masked = self._project(self._masked(value, mask), [value, mask])
            error = (
                "FALSE"
                if value.error == "FALSE"
                else f"({self.dialect.predicate(mask.text)}) AND ({value.error})"
            )
            value = SqlValue(masked, value.type, error)
        prepared: dict[str, str] = {}
        if value is not None:
            for key, sql in self.dialect.prepare(node, value).items():
                prepared[key] = (
                    self._broadcast(sql.text)
                    if isinstance(sql, SqlAggregate)
                    else self._project(sql, [value])
                )
        result = self.dialect.aggregate(node, value, prepared)
        error = value.error if value is not None else "FALSE"
        return result, error

    def failing_rows(
        self,
        conditions: Mapping[str, ir.Expr],
        scopes: Mapping[str, ir.Expr],
        limit: int | None,
    ) -> tuple[SqlQuery, dict[str, str]]:
        """Selects each row a condition matches once, with a flag per condition.

        Each condition selects its first ``limit`` matching rows in read
        order, among the rows its scope selects. All conditions are computed
        in one chain over the table, so rows need no identity: each row of
        the read appears at most once.

        Args:
            conditions: Separately validated row conditions, by key.
            scopes: Each key's separately validated scope, if it has one.
            limit: The most rows each condition selects; None for all.

        Returns:
            The query, selecting the declared columns Quollara can read and
            then the flags in read order, and each key's flag column. A flag
            is 1 for the rows its condition selected and 0 for the others.

        Raises:
            ValueError: If there are no conditions, or the limit is negative.
            UnsupportedSqlError: If a condition has no faithful lowering.
        """
        if not conditions:
            raise ValueError("a failing-row selection must not be empty")
        if limit is not None and limit < 0:
            raise ValueError("limit must not be negative")
        self._start()
        matched: dict[str, str] = {}
        for key, condition in conditions.items():
            scope = scopes.get(key)
            mask = self._mask(scope)
            with self._within(scope, mask):
                value = self._condition(self._lower(condition))
            predicate = self.dialect.predicate(value.text)
            operands = [value]
            if mask is not None:
                predicate = f"({self.dialect.predicate(mask.text)}) AND ({predicate})"
                operands.append(mask)
            matched[key] = self._project(self.dialect.boolean(predicate), operands)
        order = [self.dialect.quote(name) for name in self.order]
        selected: dict[str, str] = {}
        for key, flag in matched.items():
            selected[key] = self.dialect.predicate(flag)
            if limit is not None:
                # Each condition's rows are numbered among themselves only.
                number = self.dialect.row_number(flag, order)
                rank = self._project(number, [SqlValue(flag, pa.bool_())])
                selected[key] = f"({selected[key]}) AND {rank} <= {limit}"
        names = list(self.schema.names)
        flags = {
            key: unused_identifier(f"_check_{number}", names)
            for number, key in enumerate(selected)
        }
        # A column Quollara cannot read cannot be sent either: it is left out.
        columns = [
            self.dialect.quote(field.name)
            for field in self.schema
            if arrow.is_readable(field)
        ]
        columns += [
            f"CASE WHEN {selected[key]} THEN 1 ELSE 0 END AS {self.dialect.quote(flag)}"
            for key, flag in flags.items()
        ]
        where = " OR ".join(f"({text})" for text in selected.values())
        select = f"SELECT {', '.join(columns)} FROM {self._last} WHERE {where}"
        if order:
            select += f" ORDER BY {', '.join(order)}"
        return self._finish(select), flags

    @property
    def _last(self) -> str:
        if self._inline:
            relation = self._ctes[-1]
            assert isinstance(relation, str)  # inline relations never project
            return f"({relation})"
        return f"_q{len(self._ctes) - 1}"

    def _start(self) -> None:
        self._parameters = list(self.source.parameters)
        self._ctes = [f"SELECT * FROM {self.source.text}"]
        self._broadcasts = []
        self._cache = {}
        self._stages = {}
        self._names = [*self.schema.names, *self.order]

    def _mask(self, scope: ir.Expr | None) -> SqlValue | None:
        # A scope is evaluated on the whole table, whatever it masks.
        if scope is None:
            return None
        with self._within(None, None):
            mask = self._condition(self._lower(scope))
        if mask.error == "FALSE":
            return mask
        # A row the scope fails on is left out, as if it were false.
        kept = f"({self.dialect.predicate(mask.text)}) AND NOT ({mask.error})"
        # A null mask leaves the row out too, so the flag needs no null.
        return SqlValue(self._project(self.dialect.flag(kept), [mask]), pa.bool_())

    @contextmanager
    def _within(self, scope: ir.Expr | None, mask: SqlValue | None) -> Generator[None]:
        outer = self._scope
        self._scope = None if scope is None or mask is None else (scope, mask)
        try:
            yield
        finally:
            self._scope = outer

    def _masked(self, value: SqlValue, mask: SqlValue) -> str:
        predicate = self.dialect.predicate(mask.text)
        return f"CASE WHEN {predicate} THEN {value.text} END"

    def _windowed(self, node: ir.Expr) -> bool:
        if node not in self._windows:
            self._windows[node] = any(
                isinstance(child, ir.IsDuplicated) for child in ir.walk(node)
            )
        return self._windows[node]

    def _project(self, text: str, operands: Sequence[SqlValue] = ()) -> str:
        name = unused_identifier("_sql_value", self._names)
        self._names.append(name)
        quoted = self.dialect.quote(name)
        # A projection joins the stage after its latest operand, or after the
        # last fixed stage, rather than starting a stage of its own. Engines
        # limit query depth, and a suite has many independent expressions.
        fixed = max(i for i, stage in enumerate(self._ctes) if isinstance(stage, str))
        index = 1 + max([fixed, *(self._stages.get(v.text, 0) for v in operands)])
        if index == len(self._ctes):
            self._ctes.append([])
        stage = self._ctes[index]
        assert isinstance(stage, list)  # every stage after the last fixed one
        stage.append(f"{text} AS {quoted}")
        self._stages[quoted] = index
        return quoted

    def _broadcast(self, text: str) -> str:
        name = unused_identifier("_sql_aggregate", self._names)
        self._names.append(name)
        quoted = self.dialect.quote(name)
        self._broadcasts.append(f"{text} AS {quoted}")
        return quoted

    def _apply_broadcasts(self) -> None:
        if not self._broadcasts:
            return
        # Auxiliary aggregates share one reduction and one join. Nesting a
        # separate join per metric would repeatedly expand the input CTEs.
        source = self._last
        self._ctes.append(f"SELECT {', '.join(self._broadcasts)} FROM {source}")
        aggregate = self._last
        self._ctes.append(f"SELECT * FROM {source} CROSS JOIN {aggregate}")
        self._broadcasts = []

    def _lower(self, node: ir.Expr, *, container: bool = False) -> SqlValue:
        if isinstance(node, (ir.Col, ir.Field, ir.ListGet, ir.Element)):
            selected = typecheck.access_field(node, self.bindings)
            if (
                selected.metadata
                and b"quollara:unsupported" in selected.metadata
                and not (container and pa.types.is_nested(selected.type))
            ):
                raise UnsupportedSqlError(
                    selected.metadata[b"quollara:unsupported"].decode()
                )
        scope = self._scope
        if scope is not None and not self._windowed(node):
            scope = None
        key = (node, None if scope is None else scope[0])
        if key in self._cache:
            return self._cache[key]
        operands: list[SqlValue] = []
        if isinstance(node, ir.Col):
            field = self.schema.field(node.name)
            value = SqlValue(
                self.dialect.quote(node.name),
                arrow.value_type(field.type),
                self.invalid.get(node.name, "FALSE"),
            )
            test = None if node.missing is None else _marked(node, field)
            if test is not None:
                # A marker is missing: the value, or NULL where it is one.
                marked = self._condition(self._lower(test))
                operands = [value, marked]
                predicate = self.dialect.predicate(marked.text)
                value = SqlValue(
                    f"CASE WHEN {predicate} THEN NULL ELSE {value.text} END",
                    value.type,
                    value.error,
                )
        elif isinstance(node, ir.Element):
            value = self._elements[node.depth]
        elif isinstance(node, (ir.ListAll, ir.ListAny)):
            value = self._quantifier(node)
            operands = [self._lower(node.operand, container=True)]
        elif isinstance(node, ir.Lit):
            value = self._literal(node)
        elif isinstance(node, ir.Fails):
            # Every value carries its own error flag; this reads it, so it
            # never fails itself.
            operands = [self._lower(operand) for operand in node.operands]
            errors = [operand.error for operand in operands if operand.error != "FALSE"]
            if not errors:
                value = self._literal(ir.lit(False))
            else:
                failed = " OR ".join(f"({error})" for error in errors)
                value = SqlValue(self.dialect.flag(failed), pa.bool_())
        else:
            navigation = isinstance(node, (ir.Field, ir.ListGet, ir.ListLen))
            operands = [
                self._lower(child, container=navigation)
                for child in self._children(node)
            ]
            if isinstance(node, (ir.Not, ir.And, ir.Or, ir.CountTrue)):
                operands = [self._condition(operand) for operand in operands]
            inputs = operands
            if isinstance(node, ir.IsDuplicated) and scope is not None:
                # Rows outside the scope get missing keys, so they never join
                # a group of the scope's rows; a missing key's verdict is
                # missing either way.
                mask = scope[1]
                inputs = [
                    SqlValue(self._masked(o, mask), o.type, o.error) for o in operands
                ]
                operands = [*operands, mask]
            lowered = self.dialect.expression(node, inputs, self.bindings)
            errors = [operand.error for operand in inputs] + [lowered.error]
            error = " OR ".join(f"({e})" for e in errors if e != "FALSE") or "FALSE"
            value = SqlValue(lowered.text, lowered.type, error)
        # Even literals become columns: window partition keys cannot be
        # constants in some engines, and all expressions must have cardinality.
        # Element bodies cannot contain dataset windows. Inline their scalar
        # operations instead of building a derived table for every node; that
        # keeps deeply nested predicates small and avoids needless SQL stages.
        result = (
            value
            if self._inline
            else SqlValue(
                self._project(value.text, operands),
                value.type,
                self.dialect.predicate(
                    self._project(self.dialect.flag(value.error), operands)
                )
                if value.error != "FALSE"
                else "FALSE",
            )
        )
        self._cache[key] = result
        return result

    def _quantifier(self, node: ir.ListAll | ir.ListAny) -> SqlValue:
        array = self._lower(node.operand, container=True)
        field = typecheck.list_element(node.operand, self.bindings)
        child = SqlCompiler(
            self.dialect, self.schema, self.source, self.order, invalid=self.invalid
        )
        child.bindings = self.bindings.inside(field)
        # Correlation is visible through derived tables, but SQL engines may
        # not expose outer bindings inside a WITH definition.
        child._inline = True
        child._parameters = self._parameters
        child._prefix = self._prefix
        child._names = list(self._names)
        item = unused_identifier("_element", child._names)
        child._names.append(item)
        quoted = self.dialect.quote(item)
        if isinstance(self.dialect, SqlLambdaLists):
            child._elements = (SqlValue(quoted, field.type), *self._elements)
            body = child._condition(child._lower(node.predicate))
            return self.dialect.list_lambda(node, array, item, body)
        if not isinstance(self.dialect, SqlSubqueryLists):
            raise UnsupportedSqlError("SQL dialect does not support list predicates")
        columns = [f"{quoted} AS {quoted}"]
        # Root columns and outer elements remain lexically visible. They are
        # copied into this element relation so later projections cannot shadow
        # their bindings, including through another nested predicate.
        for name in ir.referenced_columns(node.predicate):
            selected = self.dialect.quote(name)
            columns.append(f"{selected} AS {selected}")
        bindings = [SqlValue(quoted, field.type)]
        for outer in self._elements:
            name = unused_identifier("_outer_element", child._names)
            child._names.append(name)
            alias = self.dialect.quote(name)
            columns.append(f"{outer.text} AS {alias}")
            bindings.append(SqlValue(alias, outer.type))
        child._elements = tuple(bindings)
        child._ctes = [
            f"SELECT {', '.join(columns)} "
            f"FROM {self.dialect.elements(array.text, item)}"
        ]
        body = child._condition(child._lower(node.predicate))
        # Evaluate the body once before testing both decisive and null cases.
        # Inlining a nested predicate twice at every level would double query
        # text at each nesting step. Keep its error query separate so neither
        # branch duplicates the other's recursive computation.
        predicate = self.dialect.quote(unused_identifier("_predicate", child._names))
        reduced = child._finish(
            f"SELECT {self.dialect.list_reduce(node, predicate)} FROM "
            f"(SELECT {body.text} AS {predicate} FROM {child._last})"
        ).text
        error = array.error
        if body.error != "FALSE":
            errors = child._finish(
                f"SELECT {self.dialect.count_where(body.error)} > 0 FROM {child._last}"
            ).text
            error = f"({error}) OR ({errors})"
        return SqlValue(
            f"CASE WHEN {array.text} IS NULL THEN NULL ELSE ({reduced}) END",
            pa.bool_(),
            error,
        )

    def _condition(self, value: SqlValue) -> SqlValue:
        # Type rules let an untyped (null) value stand for missing Booleans.
        # Its rows are all null, so a typed null is exact; some engines reject
        # an untyped column wherever a condition is required.
        if not pa.types.is_null(value.type):
            return value
        boolean = f"CAST(NULL AS {self.dialect.boolean_type})"
        return SqlValue(boolean, pa.bool_(), value.error)

    def _literal(self, node: ir.Lit) -> SqlValue:
        value = node.value
        dtype: pa.DataType | None
        try:
            dtype = pa.scalar(value).type
        except (OverflowError, UnicodeError, pa.ArrowException) as exc:
            if isinstance(value, int) and not isinstance(value, bool):
                dtype = (
                    pa.decimal256(len(str(abs(value))), 0)
                    if len(str(abs(value))) <= 76
                    else None
                )
                if dtype is not None:
                    from decimal import Decimal

                    value = Decimal(value)
            else:
                dtype = None
            if dtype is None:
                raise UnsupportedSqlError(
                    f"SQL cannot represent literal {node}"
                ) from exc
        if pa.types.is_decimal(dtype) and dtype.scale < 0:
            precision = dtype.precision - dtype.scale
            if precision > 76:
                raise UnsupportedSqlError(f"SQL cannot represent literal {node}")
            dtype = (
                pa.decimal128(precision, 0)
                if precision <= 38
                else pa.decimal256(precision, 0)
            )
        parameter = SqlParameter(f"{self._prefix}{len(self._parameters)}", value, dtype)
        self._parameters.append(parameter)
        return SqlValue(self.dialect.literal(parameter), dtype)

    @staticmethod
    def _children(node: ir.Node) -> list[ir.Expr]:
        children: list[ir.Expr] = []

        def remember(child: ir.Node) -> ir.Node:
            if isinstance(child, ir.Expr):
                children.append(child)
            return child

        ir.rebuild(node, remember)
        return children

    def _finish(self, select: str) -> SqlQuery:
        if self._inline:
            return SqlQuery(select, tuple(self._parameters))
        ctes = ",\n".join(
            f"_q{i} AS ({stage})"
            if isinstance(stage, str)
            else f"_q{i} AS (SELECT *, {', '.join(stage)} FROM _q{i - 1})"
            for i, stage in enumerate(self._ctes)
        )
        return SqlQuery(f"WITH {ctes}\n{select}", tuple(self._parameters))


def _marked(node: ir.Col, field: pa.Field[pa.DataType]) -> ir.Expr | None:
    """The condition true where a column's value is one of its markers.

    Built from the IR every dialect lowers: a NaN test for a float column, an
    equality for empty text and for each marker. None when no marker applies
    to the column's type.
    """
    assert node.missing is not None
    markers = node.missing
    plain = ir.Col(node.name)
    family = typecheck.family_of(field.type)
    tests: list[ir.Expr] = []
    if markers.nan and family is typecheck.TypeFamily.FLOATING:
        tests.append(ir.IsNull(plain, nan_is_missing=True))
    if markers.empty and family is typecheck.TypeFamily.STRING:
        tests.append(plain.eq(""))
    for value in typecheck.marker_values(markers, field, pa.schema([field])):
        tests.append(plain.eq(value))
    if not tests:
        return None
    marked = tests[0]
    for test in tests[1:]:
        marked = marked | test
    return marked
