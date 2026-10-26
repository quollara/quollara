"""Run a plan on one native SQL Server read, with deferred evidence transfer."""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from typing import Any

import pyarrow as pa

from quollara.core import ir, typecheck
from quollara.core.dataset import Dataset
from quollara.core.errors import ExportError, UnsupportedDatasetError
from quollara.core.export import FailingRows
from quollara.core.result import SnapshotInfo
from quollara.core.runtime import ComputeResult, Execution, Plan
from quollara.core.sql import (
    SqlCompiler,
    SqlDataset,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    UnsupportedSqlError,
    unused_identifier,
)
from quollara.runtimes.sqlserver._dialect import SQLServerDialect


class SQLServerRuntime:
    """Compute checks in SQL Server on a native remote SQL dataset.

    The source holds a stable server-side read. Only scalar results and the
    requested failing rows leave SQL Server. Evidence limits use one run-local
    order; the source's optional ordering makes that order reproducible.
    """

    @property
    def name(self) -> str:
        """Runtime name recorded in results."""
        return "sqlserver"

    def bind(self, dataset: Dataset) -> AbstractContextManager[Execution]:
        """Accepts a SQL Server SQL capability without reading or authenticating.

        Args:
            dataset: A dataset exposing a native SQL Server relation.

        Returns:
            A context holding the source's stable remote read through export.

        Raises:
            UnsupportedDatasetError: If the dataset has no SQL Server SQL read.
        """
        if not isinstance(dataset, SqlDataset) or dataset.dialect != "sqlserver":
            raise UnsupportedDatasetError(
                f"sqlserver cannot read dataset {dataset.name!r}: it reads a "
                "native SQL Server SQL relation; upload data outside Quollara"
            )
        return _bound(dataset)


@contextmanager
def _bound(dataset: SqlDataset) -> Iterator[Execution]:
    with dataset.open_sql() as relation:
        execution = _Execution(relation)
        try:
            yield execution
        finally:
            execution.active = False


class _Execution:
    def __init__(self, relation: SqlRelation) -> None:
        self._relation = relation
        self._dialect = SQLServerDialect()
        self.active = True

    @property
    def schema(self) -> pa.Schema:
        return self._relation.schema

    @property
    def snapshot(self) -> SnapshotInfo:
        return self._relation.snapshot

    def _compiler(self) -> SqlCompiler:
        return SqlCompiler(
            self._dialect, self.schema, self._relation.table, self._relation.row_id
        )

    def _problem(self, node: ir.Node) -> str:
        def integer_add(child: ir.Node) -> bool:
            if isinstance(child, ir.Add) and pa.types.is_integer(
                typecheck.addition_type(child, self.schema)
            ):
                return True
            if isinstance(child, (ir.ListAll, ir.ListAny)):
                if integer_add(child.operand):
                    return True
                with typecheck.element_scope(
                    typecheck.list_element(child.operand, self.schema)
                ):
                    return integer_add(child.predicate)
            children: list[ir.Node] = []

            def remember(value: ir.Node) -> ir.Node:
                children.append(value)
                return value

            ir.rebuild(child, remember)
            return any(integer_add(value) for value in children)

        if integer_add(node):
            return (
                "sqlserver could not compute expression: "
                "add result does not fit signed Int64"
            )
        return (
            "sqlserver could not compute expression: "
            "numeric result cannot be represented exactly"
        )

    def compute(self, plan: Plan) -> ComputeResult:
        """Computes keys independently; transfers captured evidence only at export."""
        relation = self._relation
        total = relation.query(
            SqlQuery(
                f"SELECT COUNT_BIG(*) AS n FROM {self._dialect.table(relation.table)}"
            )
        )[0]["n"]
        errors: dict[str, str] = {}
        values: dict[str, Any] = {}
        bad_scopes: dict[ir.Expr, str] = {}
        for scope in dict.fromkeys(plan.scopes.values()):
            try:
                result = relation.query(self._compiler().predicate(scope))[0]
                if result["errors"]:
                    bad_scopes[scope] = self._problem(scope)
            except (UnsupportedSqlError, SqlQueryError) as exc:
                bad_scopes[scope] = str(exc)

        def scope_error(key: str) -> bool:
            scope = plan.scopes.get(key)
            if scope is not None and scope in bad_scopes:
                errors[key] = typecheck.about_where(bad_scopes[scope])
                return True
            return False

        groups: dict[ir.Expr | None, dict[str, ir.Agg]] = {}
        nodes = {
            **plan.metrics,
            **{
                key: ir.count_where(condition)
                for key, condition in plan.failing_rows.items()
            },
        }
        for key, metric in nodes.items():
            if scope_error(key):
                continue
            try:
                self._compiler().metric(metric, plan.scopes.get(key))
                groups.setdefault(plan.scopes.get(key), {})[key] = metric
            except UnsupportedSqlError as exc:
                errors[key] = str(exc)
        measured: dict[str, Any] = {}
        for batch_scope, group in groups.items():
            measured.update(self._measure(group, batch_scope, errors))
        values.update({key: measured[key] for key in plan.metrics if key in measured})
        captures: dict[str, tuple[str, int]] = {}
        for key, condition in plan.failing_rows.items():
            if key not in measured:
                continue
            try:
                condition_scope = plan.scopes.get(key)
                count = int(measured[key])
                limit = plan.failing_rows_limit
                count = count if limit is None else min(count, limit)
                name = f"#quollara_capture_{uuid.uuid4().hex}"
                if count:
                    positions = self._compiler().positions(
                        condition, condition_scope, limit
                    )
                    identity = self._dialect.quote(relation.row_id)
                    target = self._dialect.quote(name)
                    relation.query(
                        SqlQuery(
                            f"CREATE TABLE {target} ({identity} bigint PRIMARY KEY)"
                        )
                    )
                    stages, _, select = positions.text.rpartition("\n")
                    relation.query(
                        SqlQuery(
                            f"{stages}\nINSERT INTO {target} ({identity}) {select}",
                            positions.parameters,
                        )
                    )
                captures[key] = (name, count)
            except (UnsupportedSqlError, SqlQueryError) as exc:
                errors[key] = str(exc)
        return ComputeResult(
            row_count=int(total),
            values=values,
            errors=errors,
            pending_rows=_PendingRows(self, captures) if plan.failing_rows else None,
        )

    def _measure(
        self, nodes: Mapping[str, ir.Agg], scope: ir.Expr | None, errors: dict[str, str]
    ) -> dict[str, Any]:
        try:
            result = self._relation.query(
                self._compiler().metrics(list(nodes.values()), scope)
            )[0]
        except SqlQueryError as exc:
            if len(nodes) == 1:
                errors[next(iter(nodes))] = str(exc)
                return {}
            values: dict[str, Any] = {}
            for key, node in nodes.items():
                values.update(self._measure({key: node}, scope, errors))
            return values
        values = {}
        for index, (key, node) in enumerate(nodes.items()):
            if result[f"errors_{index}"]:
                errors[key] = self._problem(node)
            else:
                value = result[f"value_{index}"]
                values[key] = (
                    float(value)
                    if isinstance(node, ir.Mean) and value is not None
                    else value
                )
        return values


class _PendingRows:
    def __init__(
        self, execution: _Execution, captures: Mapping[str, tuple[str, int]]
    ) -> None:
        self._execution = execution
        self._captures = dict(captures)

    @property
    def counts(self) -> Mapping[str, int]:
        return {key: count for key, (_, count) in self._captures.items()}

    def materialize(self) -> FailingRows:
        """Transfer the union once, preserving duplicate rows and memberships."""
        if not self._execution.active:
            raise ExportError("SQL Server read has been released")
        relation = self._execution._relation
        d = SQLServerDialect()
        identity = d.quote(relation.row_id)
        columns = [f"source.{d.quote(n)}" for n in relation.schema.names]
        names = list(relation.schema.names)
        flags = {}
        predicates = []
        for key, (table, count) in self._captures.items():
            if not count:
                continue
            name = unused_identifier("_quollara_check", names)
            names.append(name)
            flags[key] = name
            predicate = (
                f"EXISTS (SELECT 1 FROM {d.quote(table)} AS captured "
                f"WHERE captured.{identity} = source.{identity})"
            )
            predicates.append(predicate)
            columns.append(
                f"CASE WHEN {predicate} THEN CAST(1 AS bigint) ELSE CAST(0 AS "
                f"bigint) END AS {d.quote(name)}"
            )
        if not predicates:
            return FailingRows(
                pa.Table.from_batches([], schema=relation.schema),
                {key: pa.array([], pa.int64()) for key in self.counts},
            )
        query = SqlQuery(
            f"SELECT {', '.join(columns)} FROM {d.table(relation.table)} AS "
            f"source WHERE {' OR '.join(predicates)} ORDER BY source.{identity}"
        )
        try:
            downloaded = relation.fetch(query)
            rows = downloaded.select(relation.schema.names).cast(
                relation.schema, safe=True
            )
            indices = {
                key: pa.array(
                    [
                        i
                        for i, match in enumerate(downloaded[flags[key]].to_pylist())
                        if match
                    ]
                    if key in flags
                    else [],
                    pa.int64(),
                )
                for key in self.counts
            }
            if any(len(indices[key]) != count for key, count in self.counts.items()):
                raise ExportError("sqlserver returned incomplete failing rows")
            return FailingRows(rows, indices)
        except ExportError:
            raise
        except Exception as exc:
            raise ExportError(
                f"could not transfer SQL Server failing rows: {type(exc).__name__}"
            ) from exc
