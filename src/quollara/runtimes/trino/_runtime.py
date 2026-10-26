"""Run a plan on one native Trino read, with deferred evidence transfer."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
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
    SqlParameter,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    UnsupportedSqlError,
    unused_identifier,
)
from quollara.runtimes.trino._dialect import TrinoDialect


class TrinoRuntime:
    """Compute checks in Trino on a native table or view.

    The source holds a stable server-side read. Only scalar results and the
    requested failing rows leave Trino. Evidence limits use one run-local
    order; the source's optional ordering makes that order reproducible.
    """

    @property
    def name(self) -> str:
        """Runtime name recorded in results."""
        return "trino"

    def bind(self, dataset: Dataset) -> AbstractContextManager[Execution]:
        """Accepts a Trino SQL capability without reading or authenticating.

        Args:
            dataset: A dataset exposing a native Trino relation.

        Returns:
            A context holding the source's stable remote read through export.

        Raises:
            UnsupportedDatasetError: If the dataset has no Trino SQL read.
        """
        if not isinstance(dataset, SqlDataset) or dataset.dialect != "trino":
            raise UnsupportedDatasetError(
                f"trino cannot read dataset {dataset.name!r}: it reads a "
                "native Trino SQL relation; select an existing Trino table or view"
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
        self._dialect = TrinoDialect()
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
                "trino could not compute expression: "
                "add result does not fit signed Int64"
            )
        return (
            "trino could not compute expression: "
            "numeric result cannot be represented exactly"
        )

    def compute(self, plan: Plan) -> ComputeResult:
        """Computes keys independently; transfers captured evidence only at export."""
        relation = self._relation
        total = relation.query(
            SqlQuery(f"SELECT COUNT(*) AS n FROM {self._dialect.table(relation.table)}")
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
        captures: dict[str, tuple[SqlQuery, int]] = {}
        for key, condition in plan.failing_rows.items():
            if key not in measured:
                continue
            try:
                condition_scope = plan.scopes.get(key)
                count = int(measured[key])
                limit = plan.failing_rows_limit
                count = count if limit is None else min(count, limit)
                positions = self._compiler().positions(
                    condition, condition_scope, limit
                )
                captures[key] = (positions, count)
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
        self, execution: _Execution, captures: Mapping[str, tuple[SqlQuery, int]]
    ) -> None:
        self._execution = execution
        self._captures = dict(captures)

    @property
    def counts(self) -> Mapping[str, int]:
        return {key: count for key, (_, count) in self._captures.items()}

    def materialize(self) -> FailingRows:
        """Transfers the union once, retaining equal source rows and membership."""
        if not self._execution.active:
            raise ExportError("Trino read has been released")
        relation = self._execution._relation
        d = TrinoDialect()
        identity = d.quote(relation.row_id)
        members = unused_identifier("_quollara_checks", relation.schema.names)
        indexed = list(self._captures.items())
        matches = []
        parameters: list[SqlParameter] = []
        for index, (_, (query, count)) in enumerate(indexed):
            if not count:
                continue
            # Each independently compiled condition starts its own parameter
            # names. Rename only placeholders, never quoted identifiers.
            names = {p.name: f"capture{index}_{p.name}" for p in query.parameters}

            def rename(match: re.Match[str], names: dict[str, str] = names) -> str:
                return ":" + names[match[1]] if match[1] else match[0]

            sql = re.sub(
                r'"(?:""|[^"])*"|:([A-Za-z_][A-Za-z_0-9]*)', rename, query.text
            )
            parameters.extend(replace(p, name=names[p.name]) for p in query.parameters)
            matches.append(
                f"SELECT {identity}, {index} AS _check FROM ({sql}) AS capture{index}"
            )
        if not matches:
            rows = pa.Table.from_batches([], schema=relation.schema)
            return FailingRows(
                rows, {key: pa.array([], pa.int64()) for key in self.counts}
            )
        columns = ", ".join(f"source.{d.quote(name)}" for name in relation.schema.names)
        sql = (
            f"WITH matches AS ({' UNION ALL '.join(matches)}), memberships AS ("
            f"SELECT {identity}, array_sort(array_distinct(array_agg(_check))) "
            f"AS {d.quote(members)} FROM matches GROUP BY {identity}) "
            f"SELECT {columns + ', ' if columns else ''}memberships.{d.quote(members)} "
            f"FROM {d.table(relation.table)} AS source "
            f"JOIN memberships USING ({identity}) ORDER BY {identity}"
        )
        try:
            downloaded = relation.fetch(SqlQuery(sql, tuple(parameters)))
            membership = downloaded[members].to_pylist()
            rows = downloaded.select(relation.schema.names).cast(
                relation.schema, safe=True
            )
            indices = {
                key: pa.array(
                    [
                        i
                        for i, checks in enumerate(membership)
                        if checks is not None and index in checks
                    ],
                    pa.int64(),
                )
                for index, (key, _) in enumerate(indexed)
            }
            if any(len(indices[key]) != count for key, (_, count) in indexed):
                raise ExportError("trino returned incomplete failing rows")
            return FailingRows(rows, indices)
        except ExportError:
            raise
        except Exception as exc:
            raise ExportError(f"could not transfer Trino failing rows: {exc}") from exc
