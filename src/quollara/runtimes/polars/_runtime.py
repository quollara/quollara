"""The Polars runtime."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from decimal import Decimal
from typing import Any, cast

import polars as pl
import polars.selectors as cs
import pyarrow as pa
import pyarrow.compute as pc

from quollara.core import arrow, ir, typecheck
from quollara.core.dataset import Dataset, Snapshot, SnapshotDataset, take_snapshot
from quollara.core.errors import ExecutionError, UnsupportedDatasetError
from quollara.core.export import FailingRows
from quollara.core.result import SnapshotInfo
from quollara.core.runtime import ComputeResult, Execution, Plan
from quollara.core.words import written
from quollara.runtimes.polars._translate import can_translate, to_polars, to_predicate


class PolarsRuntime:
    """Computes metrics in memory with Polars.

    Reads a dataset by taking one snapshot of it per run. Loads the table
    into Polars without copying it, and computes every metric of the
    type-checked plan in a single pass, together with any failing rows the
    plan asks for.
    """

    @property
    def name(self) -> str:
        """Runtime name, recorded in run results."""
        return "polars"

    def bind(self, dataset: Dataset) -> AbstractContextManager[Execution]:
        """Accepts a dataset that takes snapshots, without reading it.

        Entering the returned context takes the snapshot, and leaving it
        lets go of the snapshot.

        Args:
            dataset: The dataset a suite checks.

        Returns:
            A context that takes one snapshot of the dataset on entering, and
            computes plans on it. Entering raises ``SourceError`` if the
            snapshot cannot be taken.

        Raises:
            UnsupportedDatasetError: If the dataset has no ``snapshot()``.
        """
        if not isinstance(dataset, SnapshotDataset):
            raise UnsupportedDatasetError(
                f"polars cannot read dataset {dataset.name!r}: it reads a "
                "dataset by taking a snapshot of it, and "
                f"{type(dataset).__name__} has no snapshot()"
            )
        return _snapshot_of(dataset)


@contextmanager
def _snapshot_of(dataset: SnapshotDataset) -> Iterator[Execution]:
    # Nothing is read until the runner enters the context.
    yield _SnapshotExecution(take_snapshot(dataset))


class _SnapshotExecution:
    """Computes plans on one snapshot of a dataset."""

    def __init__(self, snapshot: Snapshot) -> None:
        self._snapshot = snapshot

    @property
    def snapshot(self) -> SnapshotInfo:
        """Where the snapshot came from, and when it was taken."""
        return self._snapshot.info

    @property
    def schema(self) -> pa.Schema:
        """The snapshot table's schema."""
        return self._snapshot.table.schema

    def compute(self, plan: Plan) -> ComputeResult:
        """Computes every metric in the plan on the snapshot, in one pass.

        See :func:`_compute`.

        Raises:
            ExecutionError: If Polars cannot load the data.
        """
        return _compute(self._snapshot.table, plan)


def _compute(table: pa.Table, plan: Plan) -> ComputeResult:
    """Computes every metric and failing-row condition in the plan, in one batch.

    The runner has type-checked the plan against the table's schema. Before
    any data is loaded, each metric, condition, and scope is checked for
    nodes this runtime cannot translate, patterns Polars rejects, and
    literals Polars cannot hold, such as an integer beyond 128 bits. One
    that fails, or that cannot be translated, is reported in
    ``ComputeResult.errors``, and the others are still computed.

    Each key is one query, and ``collect_all`` runs them together, in
    parallel, computing what they share, such as a scope's rows, once. A
    scoped metric or condition is computed on its scope's rows alone, so
    expressions that depend on other rows, such as ``is_duplicated``, see
    only the rows in scope. A scope that cannot be computed is the error of
    every key it limits. If the batch fails, for example on an integer
    overflow, each query is collected on its own, so one data-dependent
    error does not discard the others' results.

    Failing rows are found by position in Polars, then copied from the
    Arrow table, so they keep its exact schema and values. Polars' own
    output would change types, for example ``string`` to
    ``large_string``.

    Args:
        table: The complete data of one snapshot.
        plan: The metrics to compute and failing rows to capture.

    Returns:
        The row count, a value or an error for every metric key, and the
        failing rows or an error for every condition key.

    Raises:
        ExecutionError: If Polars cannot load the data.
    """
    # Each distinct scope is checked once, under a name of its own.
    names = {
        scope: f"_s{i}" for i, scope in enumerate(dict.fromkeys(plan.scopes.values()))
    }
    scopes, scope_errors = _supported({name: scope for scope, name in names.items()})
    metrics, errors = _supported(plan.metrics)
    conditions, condition_errors = _supported(plan.failing_rows)
    errors.update(condition_errors)
    frame = _load(table)

    filters = _translated(scopes, to_predicate, table.schema, frame, scope_errors)
    scope_of: dict[str, str] = {}
    for key, scope in plan.scopes.items():
        name = names[scope]
        if name in scope_errors:
            # A filter that cannot be computed leaves nothing to compute.
            errors[key] = typecheck.about_where(scope_errors[name])
            metrics.pop(key, None)
            conditions.pop(key, None)
        else:
            scope_of[key] = name
    exprs = _translated(metrics, to_polars, table.schema, frame, errors)
    predicates = _translated(conditions, to_predicate, table.schema, frame, errors)

    # Failing-row conditions read the rows with their positions.
    position = arrow.unused_name("_position", table.column_names)
    indexed = frame.with_row_index(position)
    in_scope = {name: _rows_where(frame, where) for name, where in filters.items()}
    in_scope_indexed = {
        name: _rows_where(indexed, where) for name, where in filters.items()
    }

    def rows(key: str, *, positions: bool = False) -> pl.LazyFrame:
        # The rows a key is computed on: the table's, or its scope's.
        scope = scope_of.get(key)
        if scope is None:
            return indexed if positions else frame
        return (in_scope_indexed if positions else in_scope)[scope]

    limit = plan.failing_rows_limit
    queries = {key: rows(key).select(expr) for key, expr in exprs.items()}
    for key, predicate in predicates.items():
        evidence = _evidence_query(
            rows(key, positions=True), predicate, position, limit
        )
        queries[key] = evidence
    try:
        computed = dict(
            zip(queries, pl.collect_all(list(queries.values())), strict=True)
        )
    except pl.exceptions.PolarsError:
        computed = _one_by_one(queries, in_scope, scope_of, errors)
    positions = {
        key: _evidence_positions(computed[key], position, limit)
        for key in predicates
        if key in computed
    }
    return ComputeResult(
        row_count=table.num_rows,
        values={key: computed[key].item() for key in exprs if key in computed},
        errors=errors,
        failing_rows=_failing_rows(table, positions) if plan.failing_rows else None,
    )


def _one_by_one(
    queries: Mapping[str, pl.LazyFrame],
    scoped: Mapping[str, pl.LazyFrame],
    scope_of: Mapping[str, str],
    errors: dict[str, str],
) -> dict[str, pl.DataFrame]:
    """Collects each query on its own, so one failure leaves the others' results.

    Used only after the batch failed, for example on an overflow. Scopes are
    computed first, so a scope that fails is the error of every key it
    limits, as a ``where=`` error.
    """
    failed: dict[str, str] = {}
    for name, rows in scoped.items():
        try:
            rows.select(pl.len()).collect()
        except pl.exceptions.PolarsError as exc:
            failed[name] = typecheck.about_where(_execution_error(exc))
    computed: dict[str, pl.DataFrame] = {}
    for key, query in queries.items():
        if (scope := scope_of.get(key)) in failed:
            errors[key] = failed[scope]
            continue
        try:
            computed[key] = query.collect()
        except pl.exceptions.PolarsError as exc:
            errors[key] = _execution_error(exc)
    return computed


def _evidence_query(
    rows: pl.LazyFrame, predicate: pl.Expr, position: str, limit: int | None
) -> pl.LazyFrame:
    """Selects positions, or validates a zero-limit request without capturing."""
    if limit == 0:
        # head(0) lets the optimizer remove both the scope and predicate,
        # hiding their execution errors. Row count forces the scope to run;
        # summing the predicate forces it to run too. Discard these scalar
        # results only after execution, in _evidence_positions.
        return rows.select(
            pl.len().alias("_rows"), predicate.cast(pl.UInt32).sum().alias(position)
        )
    matching = _rows_where(rows, predicate).select(position)
    return matching if limit is None else matching.head(limit)


def _evidence_positions(
    result: pl.DataFrame, position: str, limit: int | None
) -> pa.Array[Any]:
    values = result[position].to_arrow()
    return values.slice(0, 0) if limit == 0 else values


def _execution_error(exc: pl.exceptions.PolarsError) -> str:
    reason = str(exc).splitlines()[0]
    if "conversion from `i128` to `i64` failed" in reason:
        reason = "add result does not fit signed Int64"
    return f"polars could not compute expression: {reason}"


def _rows_where(frame: pl.LazyFrame, condition: pl.Expr) -> pl.LazyFrame:
    """The rows where a condition is true; false and null are left out.

    Scopes and failing-row conditions both select rows this way. The
    condition is computed as a column before filtering on it, as metrics
    compute it. Filtering on the condition directly lets Polars' expression
    simplification rewrite ``x & ~x`` as ``false``, which is wrong where
    ``x`` is null, so the rows captured would not match the count
    (acceptance finding B6).
    """
    keep = arrow.unused_name("_in_scope", frame.collect_schema().names())
    return frame.with_columns(condition.alias(keep)).filter(pl.col(keep)).drop(keep)


def _supported[N: ir.Node](
    nodes: Mapping[str, N],
) -> tuple[dict[str, N], dict[str, str]]:
    """Leaves out what Polars cannot compute faithfully, with the reason.

    The runner has already type-checked every node. What remains are Polars'
    own limits: a node with no translation, a pattern its regex engine
    rejects, and a literal it cannot hold.
    """
    valid: dict[str, N] = {}
    errors: dict[str, str] = {}
    for key, node in nodes.items():
        unsupported = next(
            (n for n in ir.walk(node) if not can_translate(type(n))), None
        )
        if unsupported is not None:
            name = type(unsupported).__name__
            errors[key] = f"polars runtime does not support IR node {name!r}"
            continue
        if (pattern_error := _pattern_error(node)) is not None:
            errors[key] = pattern_error
            continue
        if (literal_error := _literal_error(node)) is not None:
            errors[key] = literal_error
            continue
        valid[key] = node
    return valid, errors


def _translated[N: ir.Node](
    nodes: Mapping[str, N],
    translate: Callable[[N, pa.Schema], pl.Expr],
    schema: pa.Schema,
    frame: pl.LazyFrame,
    errors: dict[str, str],
) -> dict[str, pl.Expr]:
    exprs: dict[str, pl.Expr] = {}
    for key, node in nodes.items():
        try:
            expr = translate(node, schema)
        except Exception as exc:
            # A value the checks above let through can still fail to
            # convert, such as a zoned datetime that leaves Python's range
            # in UTC. That is this key's error, not the whole run's (D10).
            # The message leaves out the expression, so a check's metrics
            # share it and its report shows it once, under its definition.
            first_line = (str(exc).splitlines() or [""])[0]
            errors[key] = (
                "polars could not translate the expression: "
                f"{type(exc).__name__}: {first_line}"
            )
            continue
        try:
            frame.select(expr.alias("_")).collect_schema()
        except pl.exceptions.PolarsError as exc:
            # The node passed the core type rules, so this is a bug in the
            # rules or the translation, not in the user's rule.
            first_line = str(exc).splitlines()[0]
            errors[key] = (
                "internal error: polars rejected a type-checked expression: "
                f"{first_line}"
            )
        else:
            exprs[key] = expr
    return exprs


def _pattern_error(node: ir.Node) -> str | None:
    """Compiles each pattern with Polars' regex engine before computing.

    Patterns are already limited to a portable subset, but an engine may
    still reject one, for example Rust's regex engine rejects a{,3}.
    """
    for child in ir.walk(node):
        if isinstance(child, ir.RegexMatch):
            try:
                pl.select(pl.lit("").str.contains(child.pattern))
            except pl.exceptions.PolarsError as exc:
                reason = str(exc).strip().splitlines()[-1].strip()
                return f"polars cannot compile pattern {child.pattern!r}: {reason}"
    return None


def _literal_error(node: ir.Node) -> str | None:
    """Refuses literals that Polars cannot hold, before computing.

    Polars' widest integer is a signed 128-bit one, and its decimals have at
    most 38 digits. A larger integer fails when translated. A decimal with
    more than 38 digits after the point translates, then makes Polars panic
    when computed, which ``except Exception`` does not catch.
    """
    for child in ir.walk(node):
        if not isinstance(child, ir.Lit):
            continue
        value = child.value
        if isinstance(value, int) and not -(2**127) <= value < 2**127:
            return (
                f"polars cannot represent the literal {written(value)}: integers "
                "must be between -2**127 and 2**127 - 1"
            )
        if isinstance(value, Decimal) and arrow.decimal_type(value) is None:
            return (
                f"polars cannot represent the literal {written(value)}: decimals "
                "must have at most 38 digits"
            )
    return None


def _failing_rows(
    table: pa.Table, positions: Mapping[str, pa.Array[Any]]
) -> FailingRows:
    """Copies each failing row once from the snapshot's table.

    Each condition's positions are mapped into the copy by binary search in
    the sorted union of all positions, rather than one hash table per
    condition.
    """
    if positions:
        union = pc.unique(pa.concat_arrays(list(positions.values()))).sort()
    else:
        union = pa.array([], pa.uint32())
    sorted_union = pl.Series(union)
    return FailingRows(
        rows=arrow.take(table, union),
        indices={
            key: sorted_union.search_sorted(pl.Series(p), side="left").to_arrow()
            for key, p in positions.items()
        },
    )


def _load(table: pa.Table) -> pl.LazyFrame:
    try:
        # Keep the record batches as separate chunks; merging them would copy
        # the whole table, which matters for paginated and file sources.
        # from_arrow returns a DataFrame for a table; its type also allows Series.
        frame = cast(pl.DataFrame, pl.from_arrow(table, rechunk=False))
        # Polars refuses to compare timestamps in different time zones, even
        # though they are instants. Converting every zoned column to UTC, and
        # zoned literals likewise, keeps comparisons and results correct.
        return frame.lazy().with_columns(
            cs.datetime(time_zone="*").dt.convert_time_zone("UTC")
        )
    except pl.exceptions.PolarsError as exc:
        raise ExecutionError(f"polars could not load the data: {exc}") from exc
