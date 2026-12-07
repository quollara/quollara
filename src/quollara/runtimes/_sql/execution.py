"""Running a plan on one held remote SQL read, shared by the SQL runtimes.

A SQL runtime is an engine: a name and a dialect. Its source holds a stable
server-side read, and only scalar results and requested failing rows leave
the engine. A plan takes one query, whatever its scopes; failing rows take
one more, sent only on request.
"""

from __future__ import annotations

from collections.abc import Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from decimal import Context, Decimal
from typing import Any

import pyarrow as pa

from quollara.core import arrow, ir, typecheck
from quollara.core.capture import FailingRows
from quollara.core.dataset import Dataset
from quollara.core.errors import (
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
    UnsupportedDatasetError,
)
from quollara.core.result import SourceInfo
from quollara.core.runtime import ComputeResult, Execution, InvalidValues, Plan
from quollara.core.sql import (
    SqlDataset,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    SqlWhere,
    open_read,
)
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
        hint: How to provide data the runtime reads, as a sentence, for its
            refusals.
    """

    name: str
    title: str
    dialect: SqlDialect
    hint: str


def bind(
    engine: SqlEngine, dataset: Dataset, where: ir.Expr | None = None
) -> AbstractContextManager[Execution]:
    """Accepts a dataset offering this engine's SQL, without reading it.

    Args:
        engine: The SQL runtime's engine.
        dataset: The dataset to check.
        where: The condition that selects the rows to check, or None. The
            source applies it in its read.

    Returns:
        A context holding the source's stable remote read through failing-row transfer.

    Raises:
        UnsupportedDatasetError: If the dataset offers no SQL read in this
            engine's dialect.
    """
    if not isinstance(dataset, SqlDataset) or dataset.dialect != engine.name:
        offers = dataset.dialect if isinstance(dataset, SqlDataset) else "none"
        raise UnsupportedDatasetError(
            f"the {engine.title} runtime reads only native {engine.title} SQL "
            f"relations, and {type(dataset).__name__} offers {offers}",
            helps=engine.hint,
        )
    return _bound(engine, dataset, where)


@contextmanager
def _bound(
    engine: SqlEngine, dataset: SqlDataset, where: ir.Expr | None
) -> Generator[Execution]:
    selection = None if where is None else _selection(engine, where)
    with open_read(dataset, selection) as relation:
        execution = _Execution(engine, relation)
        try:
            yield execution
        finally:
            execution.active = False


def _selection(engine: SqlEngine, where: ir.Expr) -> SqlWhere:
    def condition(schema: pa.Schema) -> SqlQuery:
        resolved = _checked(where, schema)
        try:
            return SqlCompiler.condition(engine.dialect, schema, resolved)
        except UnsupportedSqlError as exc:
            raise SourceError(typecheck.about_where(str(exc))) from exc

    return condition


def _checked(where: ir.Expr, schema: pa.Schema) -> ir.Expr:
    try:
        return typecheck.check_rows(where, schema)
    except QuollaraError as exc:
        raise SourceError(str(exc)) from exc


class _Execution:
    def __init__(self, engine: SqlEngine, relation: SqlRelation) -> None:
        self.engine = engine
        self.relation = relation
        self.active = True

    @property
    def schema(self) -> pa.Schema:
        return self.relation.schema

    @property
    def source(self) -> SourceInfo:
        return self.relation.snapshot

    @property
    def invalid_values(self) -> Mapping[str, InvalidValues]:
        return {
            name: invalid.values
            for name, invalid in self.relation.invalid_values.items()
        }

    def compiler(self) -> SqlCompiler:
        relation = self.relation
        conditions = {
            name: invalid.condition for name, invalid in relation.invalid_values.items()
        }
        return SqlCompiler(
            self.engine.dialect,
            self.schema,
            relation.source,
            relation.order,
            invalid=conditions,
        )

    def compute(self, plan: Plan) -> ComputeResult:
        """Computes every key in one query, unless the engine rejects it.

        The query reads every row the source holds, which are only those a
        suite's ``where=`` selects, if it has one. It computes their count,
        and every metric and failing-row count with its scope as a mask,
        which leaves out the rows the scope fails on. A scope the engine
        cannot compute makes the errors of its keys.
        """
        errors: dict[str, QuollaraError] = {}
        nodes = {
            **plan.metrics,
            **{key: ir.count_where(c) for key, c in plan.failing_rows.items()},
        }
        scopes = list(dict.fromkeys(plan.scopes.values()))
        problems: dict[ir.Expr, QuollaraError] = {}
        batch: dict[_Key, tuple[ir.Agg, ir.Expr | None]] = {
            _ROWS: (ir.row_count(), None)
        }
        for number, scope in enumerate(scopes):
            # The scope is computed on its own, so that a scope the engine
            # cannot compute is the error of its keys alone. A row it fails
            # on is left out of them, so failing there is not an error.
            computed = ir.count_where(ir.fails(scope))
            try:
                self.compiler().metric(computed)
                batch[("scope", number)] = (computed, None)
            except UnsupportedSqlError as exc:
                problems[scope] = exc
        # Each key is compiled alone first: a node with no faithful SQL is
        # that key's error, and the query of the other keys stays intact.
        for key, node in nodes.items():
            where = plan.scopes.get(key)
            if where in problems:
                continue
            try:
                self.compiler().metric(node, where)
            except UnsupportedSqlError as exc:
                errors[key] = exc
                continue
            batch[key] = (node, where)
        values, failures = self._measure(batch)
        if _ROWS in failures:
            # Even counting the rows was rejected: the run cannot go on, and
            # its error says why.
            raise failures[_ROWS]
        # A key's error names the engine's code, never the engine's own text,
        # which can quote the data; the run logs the text, with the check.
        for number, scope in enumerate(scopes):
            if ("scope", number) in failures:
                problems[scope] = failures[("scope", number)]
        for key in nodes:
            where = plan.scopes.get(key)
            if where in problems:
                # Its masked value was computed with the others, but a scope
                # that cannot be computed decides none of its keys.
                errors[key] = typecheck.about_where_error(problems[where])
                values.pop(key, None)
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
                errors[key] = exc
                continue
            count = int(values[key])
            counts[key] = count if limit is None else min(count, limit)
        pending = _PendingRows(self, plan, counts) if plan.failing_rows else None
        return ComputeResult(
            row_count=int(values[_ROWS]),
            values={key: values[key] for key in plan.metrics if key in values},
            errors=errors,
            failing_rows=pending,
        )

    def _measure(
        self, nodes: Mapping[_Key, tuple[ir.Agg, ir.Expr | None]]
    ) -> tuple[dict[_Key, Any], dict[_Key, ExecutionError]]:
        """Computes metrics in one query, halving it to isolate rejected keys.

        Returns:
            Values by key, and the error of each key without a value.
        """
        try:
            query = self.compiler().metrics(list(nodes.values()))
            row = self.relation.query(query)[0]
        except SqlQueryError as exc:
            if len(nodes) == 1:
                return {}, dict.fromkeys(nodes, exc)
            # Halving finds one rejected key in about 2 log2(n) queries,
            # where retrying each key alone takes n.
            items = list(nodes.items())
            middle = len(items) // 2
            low, low_failures = self._measure(dict(items[:middle]))
            high, high_failures = self._measure(dict(items[middle:]))
            return {**low, **high}, {**low_failures, **high_failures}
        values: dict[_Key, Any] = {}
        failures: dict[_Key, ExecutionError] = {}
        for index, (key, (node, _)) in enumerate(nodes.items()):
            if row[f"errors_{index}"]:
                failures[key] = self._problem(node)
                continue
            value = row[f"value_{index}"]
            if isinstance(node, ir.Mean) and value is not None:
                value = float(value)
            elif value is not None and self._is_boolean(node):
                # An engine without a boolean type, as MySQL, gives 1 or 0.
                value = bool(value)
            elif isinstance(value, Decimal) and isinstance(
                node, (ir.Minimum, ir.Maximum)
            ):
                value = self._at_scale(node, value)
            values[key] = value
        return values, failures

    def _at_scale(self, node: ir.Minimum | ir.Maximum, value: Decimal) -> Decimal:
        # An engine can give a decimal without its trailing zeros, as
        # BigQuery's NUMERIC does; the IR's value has its type's scale.
        dtype = typecheck.number_type(node.operand, typecheck.Bindings(self.schema))
        if not pa.types.is_decimal(dtype):
            return value
        # Decimal128 holds 38 digits; Python's default context holds 28.
        return value.quantize(Decimal(1).scaleb(-dtype.scale), context=Context(prec=38))

    def _is_boolean(self, node: ir.Agg) -> bool:
        if not isinstance(node, (ir.Minimum, ir.Maximum)):
            return False
        family = typecheck.check(node, typecheck.Bindings(self.schema))
        return family is typecheck.TypeFamily.BOOLEAN

    def _problem(self, node: ir.Node) -> ExecutionError:
        # Engines report a failed row expression without a usable cause, so
        # the message names the causes its arithmetic can have, as the IR
        # defines them, the same on every runtime.
        cause = typecheck.arithmetic_failure(node, typecheck.Bindings(self.schema))
        if cause is not None:
            return ExecutionError(cause, error_type=ErrorType.INVALID_DATA)
        return ExecutionError(
            f"{self.engine.title} cannot represent a numeric result exactly",
            error_type=ErrorType.NOT_SUPPORTED,
        )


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
            raise ExecutionError(f"{engine.title} read has been released")
        # Columns Quollara cannot read are left out, and the rows say why.
        left_out = {
            field.name: reason
            for field in execution.schema
            if (reason := arrow.unreadable_reason(field)) is not None
        }
        schema = pa.schema(f for f in execution.schema if f.name not in left_out)
        conditions = {
            key: self._plan.failing_rows[key]
            for key, count in self._counts.items()
            if count
        }
        if not conditions:
            return FailingRows(
                pa.Table.from_batches([], schema=schema),
                {key: pa.array([], pa.int64()) for key in self._counts},
                left_out=left_out,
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
            raise ExecutionError(f"{engine.title} could not send them: {exc}") from exc
        except Exception as exc:
            # Other messages can quote the user's values; sources make their
            # own errors safe to report.
            raise ExecutionError(
                f"{engine.title} could not send them ({type(exc).__name__})"
            ) from exc
        indices = {
            key: pa.array(selected.get(key, []), pa.int64()) for key in self._counts
        }
        if any(len(indices[key]) != count for key, count in self._counts.items()):
            raise ExecutionError(f"{engine.name} returned incomplete failing rows")
        return FailingRows(rows, indices, left_out=left_out)
