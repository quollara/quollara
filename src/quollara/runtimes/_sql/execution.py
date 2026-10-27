"""Running a plan on one held remote SQL read, shared by the SQL runtimes.

A SQL runtime is an engine: a name and a dialect. Its source holds a stable
server-side read, and only scalar results and requested failing rows leave
the engine. A plan takes one query for the whole table and one for each
scope; failing rows take one more, sent only at export.
"""

from __future__ import annotations

from collections.abc import Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Any

import pyarrow as pa

from quollara.core import ir, typecheck
from quollara.core.dataset import Dataset
from quollara.core.errors import ExportError, QuollaraError, UnsupportedDatasetError
from quollara.core.export import FailingRows
from quollara.core.result import SnapshotInfo
from quollara.core.runtime import ComputeResult, Execution, Plan
from quollara.core.sql import SqlDataset, SqlQueryError, SqlRelation
from quollara.runtimes._sql.compiler import (
    SqlCompiler,
    SqlDialect,
    UnsupportedSqlError,
)

# Plan keys are strings; the execution's own metrics have tuple keys.
type _Key = str | tuple[str, int]
_ROWS: _Key = ("rows", 0)


@dataclass(frozen=True)
class SqlEngine:
    """What sets one SQL runtime apart from the others.

    Attributes:
        name: The runtime's name in results, and the dialect its datasets
            offer.
        title: The engine's name in messages.
        dialect: The engine's SQL, with the IR's semantics.
        hint: How to provide data the runtime reads, for its refusals.
    """

    name: str
    title: str
    dialect: SqlDialect
    hint: str


def bind(engine: SqlEngine, dataset: Dataset) -> AbstractContextManager[Execution]:
    """Accepts a dataset offering this engine's SQL, without reading it.

    Args:
        engine: The SQL runtime's engine.
        dataset: The dataset to check.

    Returns:
        A context holding the source's stable remote read through export.

    Raises:
        UnsupportedDatasetError: If the dataset offers no SQL read in this
            engine's dialect.
    """
    if not isinstance(dataset, SqlDataset) or dataset.dialect != engine.name:
        raise UnsupportedDatasetError(
            f"{engine.name} cannot read dataset {dataset.name!r}: it reads a "
            f"native {engine.title} SQL relation; {engine.hint}"
        )
    return _bound(engine, dataset)


@contextmanager
def _bound(engine: SqlEngine, dataset: SqlDataset) -> Generator[Execution]:
    with dataset.open_sql() as relation:
        execution = _Execution(engine, relation)
        try:
            yield execution
        finally:
            execution.active = False


class _Execution:
    def __init__(self, engine: SqlEngine, relation: SqlRelation) -> None:
        self.engine = engine
        self.relation = relation
        self.active = True

    @property
    def schema(self) -> pa.Schema:
        return self.relation.schema

    @property
    def snapshot(self) -> SnapshotInfo:
        return self.relation.snapshot

    def compiler(self) -> SqlCompiler:
        relation = self.relation
        return SqlCompiler(
            self.engine.dialect, self.schema, relation.table, relation.row_id
        )

    def compute(self, plan: Plan) -> ComputeResult:
        """Computes every key in as few queries as their scopes allow.

        The first query reads the whole table: its row count, the unscoped
        metrics and failing-row counts, and the error count of each scope.
        Each scope that can be computed then takes one query.
        """
        errors: dict[str, str] = {}
        nodes = {
            **plan.metrics,
            **{key: ir.count_where(c) for key, c in plan.failing_rows.items()},
        }
        scopes = list(dict.fromkeys(plan.scopes.values()))
        problems: dict[ir.Expr, str] = {}
        first: dict[_Key, ir.Agg] = {_ROWS: ir.row_count()}
        for number, scope in enumerate(scopes):
            try:
                self.compiler().metric(ir.count_where(scope))
                first[("scope", number)] = ir.count_where(scope)
            except UnsupportedSqlError as exc:
                problems[scope] = str(exc)
        # Each key is compiled alone first: a node with no faithful SQL is
        # that key's error, and the queries of the other keys stay intact.
        batches: dict[ir.Expr | None, dict[_Key, ir.Agg]] = {}
        for key, node in nodes.items():
            where = plan.scopes.get(key)
            if where in problems:
                continue
            try:
                self.compiler().metric(node, where)
            except UnsupportedSqlError as exc:
                errors[key] = str(exc)
                continue
            batch = first if where is None else batches.setdefault(where, {})
            batch[key] = node
        values, failures = self._measure(first, None)
        if _ROWS in failures:
            raise SqlQueryError(failures[_ROWS])
        for number, scope in enumerate(scopes):
            if ("scope", number) in failures:
                problems[scope] = failures[("scope", number)]
        for where, batch in batches.items():
            if where not in problems:
                measured, failed = self._measure(batch, where)
                values.update(measured)
                failures.update(failed)
        for key in nodes:
            where = plan.scopes.get(key)
            if where in problems:
                errors[key] = typecheck.about_where(problems[where])
            elif key in failures:
                errors[key] = failures[key]
        limit = plan.failing_rows_limit
        counts: dict[str, int] = {}
        for key, condition in plan.failing_rows.items():
            if key not in values:
                continue
            try:
                self.compiler().failing_rows({key: condition}, plan.scopes, limit)
            except UnsupportedSqlError as exc:
                errors[key] = str(exc)
                continue
            count = int(values[key])
            counts[key] = count if limit is None else min(count, limit)
        pending = _PendingRows(self, plan, counts) if plan.failing_rows else None
        return ComputeResult(
            row_count=int(values[_ROWS]),
            values={key: values[key] for key in plan.metrics if key in values},
            errors=errors,
            pending_rows=pending,
        )

    def _measure(
        self, nodes: Mapping[_Key, ir.Agg], scope: ir.Expr | None
    ) -> tuple[dict[_Key, Any], dict[_Key, str]]:
        """Computes metrics in one query, halving it to isolate rejected keys.

        Returns:
            Values by key, and the problem of each key without a value.
        """
        try:
            query = self.compiler().metrics(list(nodes.values()), scope)
            row = self.relation.query(query)[0]
        except SqlQueryError as exc:
            if len(nodes) == 1:
                return {}, {key: str(exc) for key in nodes}
            # Halving finds one rejected key in about 2 log2(n) queries,
            # where retrying each key alone takes n.
            items = list(nodes.items())
            middle = len(items) // 2
            low, low_failures = self._measure(dict(items[:middle]), scope)
            high, high_failures = self._measure(dict(items[middle:]), scope)
            return {**low, **high}, {**low_failures, **high_failures}
        values: dict[_Key, Any] = {}
        failures: dict[_Key, str] = {}
        for index, (key, node) in enumerate(nodes.items()):
            if row[f"errors_{index}"]:
                failures[key] = self._problem(node)
                continue
            value = row[f"value_{index}"]
            if isinstance(node, ir.Mean) and value is not None:
                value = float(value)
            values[key] = value
        return values, failures

    def _problem(self, node: ir.Node) -> str:
        # Engines report a failed row expression without a usable cause, so
        # the message names the only one an integer sum can have.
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

        cause = (
            "add result does not fit signed Int64"
            if integer_add(node)
            else "numeric result cannot be represented exactly"
        )
        return f"{self.engine.name} could not compute expression: {cause}"


class _PendingRows:
    def __init__(
        self, execution: _Execution, plan: Plan, counts: Mapping[str, int]
    ) -> None:
        self._execution = execution
        self._plan = plan
        self._counts = dict(counts)

    @property
    def counts(self) -> Mapping[str, int]:
        return self._counts

    def materialize(self) -> FailingRows:
        """Transfers every selected row once, with each key's memberships."""
        execution = self._execution
        engine = execution.engine
        if not execution.active:
            raise ExportError(f"{engine.title} read has been released")
        schema = execution.schema
        conditions = {
            key: self._plan.failing_rows[key]
            for key, count in self._counts.items()
            if count
        }
        if not conditions:
            return FailingRows(
                pa.Table.from_batches([], schema=schema),
                {key: pa.array([], pa.int64()) for key in self._counts},
            )
        try:
            query, flags = execution.compiler().failing_rows(
                conditions, self._plan.scopes, self._plan.failing_rows_limit
            )
            downloaded = execution.relation.fetch(query)
            rows = downloaded.select(schema.names).cast(schema, safe=True)
            selected = {
                key: [i for i, flag in enumerate(downloaded[flag].to_pylist()) if flag]
                for key, flag in flags.items()
            }
        except QuollaraError as exc:
            raise ExportError(
                f"could not transfer {engine.title} failing rows: {exc}"
            ) from exc
        except Exception as exc:
            # Other messages can quote the user's values; sources make their
            # own errors safe to report.
            raise ExportError(
                f"could not transfer {engine.title} failing rows: {type(exc).__name__}"
            ) from exc
        indices = {
            key: pa.array(selected.get(key, []), pa.int64()) for key in self._counts
        }
        if any(len(indices[key]) != count for key, count in self._counts.items()):
            raise ExportError(f"{engine.name} returned incomplete failing rows")
        return FailingRows(rows, indices)
