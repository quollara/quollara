"""Staged, parameterized SQL from type-checked IR, shared by the SQL runtimes.

The compiler builds ordered projections so window-dependent row expressions
can be nested and aggregated. Projections of the same depth share a stage, so
a query's depth follows its deepest expression, not its number of expressions.
A dialect defines operations' exact semantics; the compiler carries per-row
error flags independently of nullable values.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import pyarrow as pa

from quollara.core import arrow, ir, typecheck
from quollara.core.errors import QuollaraError
from quollara.core.sql import SqlParameter, SqlQuery, unused_identifier


class UnsupportedSqlError(QuollaraError):
    """An expression cannot be represented faithfully by a SQL dialect."""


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

    def positions(
        self, source: str, identity: str, predicate: str, limit: int | None
    ) -> str:
        """Selects matching identities, the first ``limit`` in read order.

        Unlimited selections are unordered: they are stages of a larger query,
        whose final ``ORDER BY`` sets the order.
        """
        query = f"SELECT {identity} FROM {source} WHERE {predicate}"
        if limit is None:
            return query
        return f"{query} ORDER BY {identity} LIMIT {limit}"


class SqlDialect(Protocol):
    """Engine-specific SQL with the IR's semantics."""

    @property
    def boolean_type(self) -> str:
        """The type that gives untyped values a Boolean type in conditions."""
        ...

    def quote(self, name: str) -> str:
        """Quotes one identifier, including punctuation or reserved words."""
        ...

    def table(self, path: tuple[str, ...]) -> str:
        """Quotes a structured relation name."""
        ...

    def literal(self, parameter: SqlParameter) -> str:
        """Returns the placeholder for a typed parameter."""
        ...

    def expression(
        self, node: ir.Expr, operands: Sequence[SqlValue], schema: pa.Schema
    ) -> SqlValue:
        """Lowers an expression whose operands are already projected columns."""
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

    def positions(
        self, source: str, identity: str, predicate: str, limit: int | None
    ) -> str:
        """Selects matching identities, the first ``limit`` in read order."""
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

    Each public method starts a new query. A scope is evaluated on the whole
    relation before filtering; row-dependent expressions are then rebuilt on
    only that subset. Callers validate the scope's errors before its queries.
    A query holds one chain of stages per scope, each named by a prefix.
    """

    def __init__(
        self,
        dialect: SqlDialect,
        schema: pa.Schema,
        table: tuple[str, ...],
        row_id: str,
    ) -> None:
        """Binds query construction to a dialect and declared relation schema.

        Args:
            dialect: Backend's semantic SQL implementation.
            schema: Declared source types used by core type checking.
            table: Structured name of the stable remote read.
            row_id: Identity column owned by the read.
        """
        self.dialect = dialect
        self.schema = schema
        self.table = table
        self.row_id = row_id
        # A stage is fixed SQL, or the columns projected from the stage before.
        self._ctes: list[str | list[str]] = []
        self._prefix = "_q"
        self._stages: dict[str, int] = {}
        self._parameters: list[SqlParameter] = []
        self._cache: dict[ir.Expr, SqlValue] = {}
        self._names: list[str] = []
        self._broadcasts: list[str] = []
        self._inline = False
        self._elements: tuple[SqlValue, ...] = ()

    def metric(self, node: ir.Agg, scope: ir.Expr | None = None) -> SqlQuery:
        """Returns a scalar ``value`` and count of row ``errors``.

        Args:
            node: Type-checked aggregation.
            scope: Optional, separately validated subset condition.

        Raises:
            UnsupportedSqlError: If a node or literal has no faithful lowering.
        """
        self._start(scope)
        result, error = self._aggregation(node)
        self._apply_broadcasts()
        return self._finish(
            f"SELECT {result} AS value, "
            f"{self.dialect.count_where(error)} AS errors FROM {self._last}"
        )

    def metrics(
        self, nodes: Sequence[ir.Agg], scope: ir.Expr | None = None
    ) -> SqlQuery:
        """Batches compatible metrics with ``value_i`` and ``errors_i`` columns.

        Args:
            nodes: Nonempty sequence of separately supported aggregations.
            scope: Their shared, separately validated subset condition.

        Raises:
            ValueError: If no metrics were supplied.
            UnsupportedSqlError: If a node has no faithful lowering.
        """
        if not nodes:
            raise ValueError("a SQL metric batch must not be empty")
        self._start(scope)
        columns = []
        for index, node in enumerate(nodes):
            result, error = self._aggregation(node)
            columns.extend(
                [
                    f"{result} AS value_{index}",
                    f"{self.dialect.count_where(error)} AS errors_{index}",
                ]
            )
        self._apply_broadcasts()
        return self._finish(f"SELECT {', '.join(columns)} FROM {self._last}")

    def _aggregation(self, node: ir.Agg) -> tuple[str, str]:
        children = [n for n in self._children(node) if isinstance(n, ir.Expr)]
        value = self._lower(children[0]) if children else None
        if value is not None and isinstance(node, ir.CountWhere):
            value = self._condition(value)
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
        order, among the rows its scope selects. Conditions with the same
        scope share one chain of stages, so the query's depth stays that of
        its deepest condition.

        Args:
            conditions: Separately validated row conditions, by key.
            scopes: Each key's separately validated scope, if it has one.
            limit: The most rows each condition selects; None for all.

        Returns:
            The query, selecting the declared columns and then the flags in
            read order, and each key's flag column. A flag is 1 for the rows
            its condition selected and 0 for the others.

        Raises:
            ValueError: If there are no conditions, or the limit is negative.
            UnsupportedSqlError: If a condition has no faithful lowering.
        """
        if not conditions:
            raise ValueError("a failing-row selection must not be empty")
        if limit is not None and limit < 0:
            raise ValueError("limit must not be negative")
        self._parameters = []
        identity = self.dialect.quote(self.row_id)
        groups: dict[ir.Expr | None, list[str]] = {}
        for key in conditions:
            groups.setdefault(scopes.get(key), []).append(key)
        stages: list[str] = []
        selections: list[tuple[str, str]] = []
        for number, (scope, keys) in enumerate(groups.items()):
            self._chain(scope, f"_q{number}_")
            predicates = {
                key: self.dialect.predicate(
                    self._condition(self._lower(conditions[key])).text
                )
                for key in keys
            }
            stages.extend(self._rendered())
            for key in keys:
                name = f"_qm{len(selections)}"
                selected = self.dialect.positions(
                    self._last, identity, predicates[key], limit
                )
                stages.append(f"{name} AS ({selected})")
                selections.append((key, name))
        names = [*self.schema.names, self.row_id]
        check = self.dialect.quote(unused_identifier("_check", names))
        flags = {
            key: unused_identifier(f"_check_{number}", names)
            for number, (key, _) in enumerate(selections)
        }
        stages.append(
            "_qmatches AS ("
            + " UNION ALL ".join(
                f"SELECT {identity}, {number} AS {check} FROM {name}"
                for number, (_, name) in enumerate(selections)
            )
            + ")"
        )
        # One flag column per condition, rather than a list of conditions per
        # row, keeps the membership in standard SQL every engine runs.
        memberships = ", ".join(
            f"MAX(CASE WHEN {check} = {number} THEN 1 ELSE 0 END) "
            f"AS {self.dialect.quote(flags[key])}"
            for number, (key, _) in enumerate(selections)
        )
        stages.append(
            f"_qflags AS (SELECT {identity}, {memberships} "
            f"FROM _qmatches GROUP BY {identity})"
        )
        columns = [f"source.{self.dialect.quote(n)}" for n in self.schema.names]
        columns += [f"_qflags.{self.dialect.quote(flag)}" for flag in flags.values()]
        select = (
            f"SELECT {', '.join(columns)} "
            f"FROM {self.dialect.table(self.table)} AS source "
            f"JOIN _qflags ON source.{identity} = _qflags.{identity} "
            f"ORDER BY source.{identity}"
        )
        text = "WITH " + ",\n".join(stages) + "\n" + select
        return SqlQuery(text, tuple(self._parameters)), flags

    @property
    def _last(self) -> str:
        if self._inline:
            relation = self._ctes[-1]
            assert isinstance(relation, str)  # inline relations never project
            return f"({relation})"
        return f"{self._prefix}{len(self._ctes) - 1}"

    def _start(self, scope: ir.Expr | None) -> None:
        self._parameters = []
        self._chain(scope, "_q")

    def _chain(self, scope: ir.Expr | None, prefix: str) -> None:
        # Parameters belong to the whole query, so that chains share them.
        self._prefix = prefix
        self._ctes = [f"SELECT * FROM {self.dialect.table(self.table)}"]
        self._broadcasts = []
        self._cache = {}
        self._stages = {}
        self._names = [*self.schema.names, self.row_id]
        if scope is not None:
            selected = self._condition(self._lower(scope))
            self._ctes.append(
                f"SELECT * FROM {self._last} WHERE "
                f"{self.dialect.predicate(selected.text)}"
            )
            # Windows and wholly scalar expressions now see the subset's rows.
            self._cache = {}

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
            selected = typecheck.access_field(node, self.schema)
            if (
                selected.metadata
                and b"quollara:unsupported" in selected.metadata
                and not (container and pa.types.is_nested(selected.type))
            ):
                raise UnsupportedSqlError(
                    selected.metadata[b"quollara:unsupported"].decode()
                )
        if node in self._cache:
            return self._cache[node]
        operands: list[SqlValue] = []
        if isinstance(node, ir.Col):
            field = self.schema.field(node.name)
            value = SqlValue(
                self.dialect.quote(node.name), arrow.value_type(field.type)
            )
        elif isinstance(node, ir.Element):
            value = self._elements[node.depth]
        elif isinstance(node, (ir.ListAll, ir.ListAny)):
            value = self._quantifier(node)
            operands = [self._cache[node.operand]]
        elif isinstance(node, ir.Lit):
            value = self._literal(node)
        else:
            navigation = isinstance(node, (ir.Field, ir.ListGet, ir.ListLen))
            operands = [
                self._lower(child, container=navigation)
                for child in self._children(node)
            ]
            if isinstance(node, ir.RegexMatch):
                operands.append(self._literal(ir.lit(node.pattern)))
            if isinstance(node, (ir.Not, ir.And, ir.Or, ir.CountTrue)):
                operands = [self._condition(operand) for operand in operands]
            lowered = self.dialect.expression(node, operands, self.schema)
            errors = [operand.error for operand in operands] + [lowered.error]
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
                    self._project(self.dialect.boolean(value.error), operands)
                )
                if value.error != "FALSE"
                else "FALSE",
            )
        )
        self._cache[node] = result
        return result

    def _quantifier(self, node: ir.ListAll | ir.ListAny) -> SqlValue:
        array = self._lower(node.operand, container=True)
        field = typecheck.list_element(node.operand, self.schema)
        child = SqlCompiler(self.dialect, self.schema, self.table, self.row_id)
        # Correlation is visible through derived tables, but SQL engines may
        # not expose outer bindings inside a WITH definition.
        child._inline = True
        child._parameters = self._parameters
        child._names = list(self._names)
        item = unused_identifier("_element", child._names)
        child._names.append(item)
        quoted = self.dialect.quote(item)
        if isinstance(self.dialect, SqlLambdaLists):
            child._elements = (SqlValue(quoted, field.type), *self._elements)
            with typecheck.element_scope(field):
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
        with typecheck.element_scope(field):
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
        parameter = SqlParameter(f"p{len(self._parameters)}", value, dtype)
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

    def _rendered(self) -> list[str]:
        prefix = self._prefix
        return [
            f"{prefix}{i} AS ({stage})"
            if isinstance(stage, str)
            else f"{prefix}{i} AS (SELECT *, {', '.join(stage)} FROM {prefix}{i - 1})"
            for i, stage in enumerate(self._ctes)
        ]

    def _finish(self, select: str) -> SqlQuery:
        if self._inline:
            return SqlQuery(select, tuple(self._parameters))
        ctes = ",\n".join(self._rendered())
        return SqlQuery(f"WITH {ctes}\n{select}", tuple(self._parameters))
