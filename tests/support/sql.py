"""Small SQL collaborators: a SQLite dialect, and a held read of a SQLite table."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from typing import Any

import pyarrow as pa

from quollara.core import arrow, ir, typecheck
from quollara.core.dataset import Dataset
from quollara.core.errors import ExecutionError
from quollara.core.result import SourceInfo
from quollara.core.runtime import Execution
from quollara.core.sql import (
    SqlInvalidValues,
    SqlParameter,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    SqlWhere,
)
from quollara.runtimes._sql.compiler import SqlSyntax, SqlValue, UnsupportedSqlError
from quollara.runtimes._sql.execution import SqlEngine, bind


class SQLiteDialect(SqlSyntax):
    """Enough of the IR in SQLite to run the shared SQL execution for real.

    Integer additions flag the rows where SQLite overflows to a float, as an
    engine flags an exact result it cannot represent. ``matches`` lowers to
    SQLite's ``REGEXP``, which has no implementation by default, so SQLite
    rejects any query using it, as an engine rejects an expression.
    """

    def quote(self, name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    def literal(self, parameter: SqlParameter) -> str:
        return f":{parameter.name}"

    def elements(self, array: str, name: str) -> str:
        return f"(SELECT value AS {self.quote(name)} FROM json_each({array}))"

    def list_reduce(self, node: ir.ListAll | ir.ListAny, predicate: str) -> str:
        decisive = "FALSE" if isinstance(node, ir.ListAll) else "TRUE"
        identity = "TRUE" if isinstance(node, ir.ListAll) else "FALSE"
        return (
            f"CASE WHEN {self.count_where(f'{predicate} IS {decisive}')} > 0 "
            f"THEN {decisive} WHEN {self.count_where(f'{predicate} IS NULL')} > 0 "
            f"THEN NULL ELSE {identity} END"
        )

    def expression(
        self, node: ir.Expr, operands: Sequence[SqlValue], bindings: typecheck.Bindings
    ) -> SqlValue:
        text = [o.text for o in operands]
        match node:
            case ir.Field():
                path = ("$." + json.dumps(node.name)).replace("'", "''")
                return SqlValue(
                    f"json_extract({text[0]}, '{path}')",
                    typecheck.access_field(node, bindings).type,
                )
            case ir.IsNull():
                return SqlValue(f"{text[0]} IS NULL", pa.bool_())
            case ir.Not():
                return SqlValue(f"NOT {text[0]}", pa.bool_())
            case ir.And():
                return SqlValue(f"({text[0]}) AND ({text[1]})", pa.bool_())
            case ir.Or():
                return SqlValue(f"({text[0]}) OR ({text[1]})", pa.bool_())
            case ir.Compare(op):
                symbol = {
                    "eq": "=",
                    "ne": "!=",
                    "gt": ">",
                    "ge": ">=",
                    "lt": "<",
                    "le": "<=",
                }[op]
                return SqlValue(f"{text[0]} {symbol} {text[1]}", pa.bool_())
            case ir.IsDuplicated():
                return SqlValue(
                    f"COUNT(*) OVER (PARTITION BY {', '.join(text)}) > 1", pa.bool_()
                )
            case ir.Add():
                a, b = text
                overflow = (
                    f"typeof({a}) = 'integer' AND typeof({b}) = 'integer' "
                    f"AND typeof({a} + {b}) = 'real'"
                )
                return SqlValue(f"{a} + {b}", pa.int64(), overflow)
            case ir.RegexMatch():
                # The dialects write the pattern themselves, as hex text.
                encoded = node.pattern.encode().hex()
                return SqlValue(
                    f"{text[0]} REGEXP CAST(X'{encoded}' AS TEXT)", pa.bool_()
                )
        raise UnsupportedSqlError("test dialect cannot lower this node")

    def prepare(self, node: ir.Agg, value: SqlValue) -> Mapping[str, str]:
        return {}

    def count_where(self, predicate: str) -> str:
        return f"COUNT(CASE WHEN {predicate} THEN 1 END)"

    def aggregate(
        self, node: ir.Agg, value: SqlValue | None, prepared: Mapping[str, str]
    ) -> str:
        if isinstance(node, ir.RowCount):
            return "COUNT(*)"
        assert value is not None
        if isinstance(node, ir.CountWhere):
            return self.count_where(value.text)
        if isinstance(node, ir.Count):
            return f"COUNT({value.text})"
        if isinstance(node, ir.Minimum):
            return f"MIN({value.text})"
        if isinstance(node, ir.Maximum):
            return f"MAX({value.text})"
        raise UnsupportedSqlError("test dialect cannot aggregate this node")


SQLITE = SqlEngine(
    name="sqlite", title="SQLite", dialect=SQLiteDialect(), hint="Load it into SQLite."
)
"""A SQL engine for the shared execution, running in this process."""


class SQLiteRelation:
    """A held read of one SQLite table, recording the queries it runs.

    Rows are numbered in the order given. Lists and structs are stored as
    JSON, which the SQLite dialect's list predicates read.
    """

    source = SqlQuery('"data"')
    order = ("_id",)

    def __init__(self, data: pa.Table) -> None:
        self.schema = data.schema
        self.snapshot = SourceInfo(
            name="sqlite", taken_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        self.invalid_values: dict[str, SqlInvalidValues] = {}
        self.connection = sqlite3.connect(":memory:")
        self.queries: list[SqlQuery] = []
        self.held = False
        names = ", ".join(self._quote(name) for name in data.column_names)
        self.connection.execute(f"CREATE TABLE data (_id INTEGER, {names})")
        rows = [
            (index, *(self._stored(row[name]) for name in data.column_names))
            for index, row in enumerate(data.to_pylist())
        ]
        marks = ", ".join("?" for _ in range(data.num_columns + 1))
        self.connection.executemany(f"INSERT INTO data VALUES ({marks})", rows)

    @staticmethod
    def _quote(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    @staticmethod
    def _stored(value: Any) -> Any:
        return json.dumps(value) if isinstance(value, (list, dict)) else value

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        if not self.held:
            raise ExecutionError("SQLite read has been released")
        self.queries.append(query)
        parameters = {p.name: p.value for p in query.parameters}
        try:
            cursor = self.connection.execute(query.text, parameters)
        except sqlite3.OperationalError as exc:
            # As an engine's rejection, with the engine's own code.
            raise SqlQueryError(
                f"sqlite rejected query: {exc}", engine_code=exc.sqlite_errorname
            ) from exc
        except sqlite3.Error as exc:
            raise ExecutionError(f"sqlite failed: {exc}") from exc
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def fetch(self, query: SqlQuery) -> pa.Table:
        rows = self.query(query)
        # Columns the query adds beside the declared ones are its flags.
        extras = [n for n in (rows[0] if rows else {}) if n not in self.schema.names]
        # As every source: a column Quollara cannot read is never sent.
        declared = arrow.readable(self.schema)
        schema = pa.schema([*declared, *(pa.field(n, pa.int64()) for n in extras)])
        return pa.Table.from_pylist(rows, schema=schema)


class SQLiteDataset:
    """A dataset offering its table as a SQLite SQL read.

    A condition to select rows is applied as a subquery, and kept in
    ``condition`` for tests to inspect.
    """

    name = "sqlite table"
    dialect = "sqlite"
    delivery_kind = "table"

    def __init__(self, data: pa.Table) -> None:
        self.relation = SQLiteRelation(data)
        self.release_error: Exception | None = None
        self.condition: SqlQuery | None = None

    @contextmanager
    def open_sql(self, where: SqlWhere | None = None) -> Iterator[SqlRelation]:
        self.condition = None if where is None else where(self.relation.schema)
        if self.condition is not None:
            self.relation.source = SqlQuery(
                f'(SELECT * FROM "data" WHERE {self.condition.text})',
                self.condition.parameters,
            )
        self.relation.held = True
        try:
            yield self.relation
        finally:
            self.relation.held = False
            if self.release_error is not None:
                raise self.release_error


class SQLiteRuntime:
    """The shared SQL execution on SQLite, as a runtime for whole runs."""

    name = "sqlite"

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        return bind(SQLITE, dataset, where)
