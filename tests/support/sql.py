"""Small SQL collaborators: a real SQLite dialect and scripted service boundary."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pyarrow as pa

from quollara.core import ir, typecheck
from quollara.core.errors import ExportError
from quollara.core.result import SnapshotInfo
from quollara.core.sql import (
    SqlParameter,
    SqlQuery,
    SqlRelation,
    SqlSyntax,
    SqlValue,
    UnsupportedSqlError,
)


class SQLiteDialect(SqlSyntax):
    def quote(self, name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    def table(self, path: tuple[str, ...]) -> str:
        return ".".join(self.quote(p) for p in path)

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
        self, node: ir.Expr, operands: Sequence[SqlValue], schema: pa.Schema
    ) -> SqlValue:
        text = [o.text for o in operands]
        match node:
            case ir.Field():
                path = ("$." + json.dumps(node.name)).replace("'", "''")
                return SqlValue(
                    f"json_extract({text[0]}, '{path}')",
                    typecheck.access_field(node, schema).type,
                )
            case ir.IsNull():
                return SqlValue(f"{text[0]} IS NULL", pa.bool_())
            case ir.Not():
                return SqlValue(f"NOT {text[0]}", pa.bool_())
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
        raise UnsupportedSqlError("test dialect cannot aggregate this node")


class ScriptedRelation:
    """Control a remote service boundary without replacing planning or the runner."""

    table = ("_SESSION", "held")
    row_id = "_id"

    def __init__(self, replies: list[list[dict[str, Any]] | Exception]) -> None:
        self.schema = pa.schema([("n", pa.int64())])
        self.snapshot = SnapshotInfo(
            source="scripted SQL", taken_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        self.replies = iter(replies)
        self.queries: list[SqlQuery] = []
        self.held = False
        self.fetch_error: Exception | None = None
        self.download = pa.table({"n": [1, 1], "_quollara_checks": [[0, 1], [0, 1]]})

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        self.queries.append(query)
        result = next(self.replies)
        if isinstance(result, Exception):
            raise result
        return result

    def fetch(self, query: SqlQuery) -> pa.Table:
        if not self.held:
            raise ExportError("read was released")
        if self.fetch_error is not None:
            raise self.fetch_error
        return self.download


class ScriptedDataset:
    name = "scripted"
    dialect = "bigquery"

    def __init__(self, relation: ScriptedRelation) -> None:
        self.relation = relation
        self.release_error: Exception | None = None

    @contextmanager
    def open_sql(self) -> Iterator[SqlRelation]:
        self.relation.held = True
        try:
            yield self.relation
        finally:
            self.relation.held = False
            if self.release_error is not None:
                raise self.release_error
