"""The Polars runtime."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from decimal import Decimal
from typing import Any, cast

import polars as pl
import pyarrow as pa
import pyarrow.compute as pc

from quollara.core import arrow, ir, parse, typecheck
from quollara.core.capture import FailingRows, InMemoryRows
from quollara.core.dataset import (
    FROM_TEXT,
    Dataset,
    Snapshot,
    SnapshotDataset,
    take_snapshot,
    typed_schema,
)
from quollara.core.errors import (
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
    UnsupportedDatasetError,
)
from quollara.core.parse import Declared
from quollara.core.result import SourceInfo
from quollara.core.runtime import ComputeResult, Execution, InvalidValues, Plan
from quollara.core.words import written
from quollara.runtimes.polars._translate import rust_pattern, to_predicate, translate


class PolarsRuntime:
    """Computes checks in memory with Polars; the default runtime.

    Each run takes one snapshot of the dataset, and computes every check on
    it together. A suite's ``where=`` condition filters the snapshot, so the
    source still reads every row.
    """

    @property
    def name(self) -> str:
        """Runtime name, recorded in run results."""
        return "polars"

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        """Accepts a dataset that takes snapshots, without reading it.

        Entering the returned context takes the snapshot, and leaving it
        lets go of the snapshot.

        Args:
            dataset: The dataset a suite checks.
            where: The condition that selects the rows to check, or None.

        Returns:
            A context that takes one snapshot of the dataset on entering,
            keeps the rows ``where`` selects, and computes plans on them.
            Entering raises ``SourceError`` if the snapshot cannot be taken
            or the condition cannot be applied to it.

        Raises:
            UnsupportedDatasetError: If the dataset has no ``snapshot()``.
        """
        if not isinstance(dataset, SnapshotDataset):
            raise UnsupportedDatasetError(
                "PolarsRuntime reads a dataset by taking a snapshot of it, and "
                f"{type(dataset).__name__} has no snapshot()"
            )
        return _snapshot_of(dataset, where)


@contextmanager
def _snapshot_of(
    dataset: SnapshotDataset, where: ir.Expr | None
) -> Iterator[Execution]:
    # Nothing is read until the runner enters the context.
    snapshot = take_snapshot(dataset)
    if where is not None:
        snapshot = _selected(snapshot, where)
    yield _SnapshotExecution(snapshot)


def _selected(snapshot: Snapshot, where: ir.Expr) -> Snapshot:
    """Keeps the snapshot's rows where a suite's condition is true.

    Raises:
        SourceError: If the condition does not fit the snapshot, or Polars
            cannot compute it. The message starts with ``where=``.
    """
    table = snapshot.table
    try:
        condition = typecheck.check_rows(where, snapshot.schema)
    except QuollaraError as exc:
        raise SourceError(str(exc)) from exc
    _, errors = _supported({"where": condition}, snapshot.schema)
    if errors:
        problem = errors["where"]
        raise SourceError(typecheck.about_where(str(problem))) from problem
    columns = list(ir.referenced_columns(condition))
    text = _text_markers(snapshot.schema, condition)
    read, masks = _loadable(table, columns, snapshot.declared, text)
    keep = arrow.unused_name("_selected", read.column_names)
    try:
        predicate = to_predicate(condition, read.schema, masks)
        if ir.can_fail(condition, columns=masks):
            # A row it fails on is kept: it is invalid for every check.
            predicate = predicate.fill_null(False) | translate(
                ir.fails(condition), read.schema, masks
            )
        # Computed as a column, so a condition without columns still gives
        # one value per row, and x & ~x stays null where x is null.
        selected = (
            _load(read).with_columns(predicate.alias(keep)).select(keep).collect()
        )
    except Exception as exc:
        # Polars's message can quote the data; the run logs it.
        raise SourceError(
            f"where=: polars could not compute the condition ({type(exc).__name__})"
        ) from exc
    # Rows where the condition is null are left out. arrow.take keeps the
    # exact schema for every type, where filter has no view types.
    positions = selected.with_row_index("_position").filter(pl.col(keep))
    kept = arrow.take(table, positions["_position"].to_arrow())
    return Snapshot(kept, snapshot.info, snapshot.declared)


class _SnapshotExecution:
    """Computes plans on one snapshot of a dataset."""

    def __init__(self, snapshot: Snapshot) -> None:
        self._snapshot = snapshot

    @property
    def source(self) -> SourceInfo:
        """Where the snapshot came from, and when it was taken."""
        return self._snapshot.info

    @property
    def schema(self) -> pa.Schema:
        """The snapshot's schema, each declared column of its declared type."""
        return self._snapshot.schema

    @property
    def invalid_values(self) -> Mapping[str, InvalidValues]:
        """The declared columns: a value their type cannot hold is invalid."""
        return {
            name: InvalidValues(declared.expected, declared.helps)
            for name, declared in self._snapshot.declared.items()
        }

    def compute(self, plan: Plan) -> ComputeResult:
        """Computes a plan on the snapshot, as :class:`Execution` specifies.

        Raises:
            ExecutionError: If Polars fails as a whole, such as by panicking.
        """
        try:
            return _compute(self._snapshot.table, plan, self._snapshot.declared)
        except pl.exceptions.PanicException as exc:
            # A panic is a bug in Polars; it must not escape the run.
            raise ExecutionError(f"polars failed ({type(exc).__name__})") from exc


def _compute(
    table: pa.Table, plan: Plan, declared: Mapping[str, Declared]
) -> ComputeResult:
    """Computes a plan on one snapshot's table.

    Args:
        table: The complete data of one snapshot.
        plan: The type-checked plan.
        declared: The table's columns read as text, with their types.

    Returns:
        The row count, and a value, failing rows, or an error for every key.

    Raises:
        ExecutionError: If Polars cannot load the columns the plan reads.
    """
    # Before loading anything, leave out what Polars cannot compute
    # faithfully, as that key's error. Each distinct scope is checked once,
    # under a name of its own.
    names = {
        scope: f"_s{i}" for i, scope in enumerate(dict.fromkeys(plan.scopes.values()))
    }
    named_scopes = {name: scope for scope, name in names.items()}
    typed = typed_schema(table.schema, declared)
    scopes, scope_errors = _supported(named_scopes, typed)
    metrics, errors = _supported(plan.metrics, typed)
    conditions, condition_errors = _supported(plan.failing_rows, typed)
    errors.update(condition_errors)
    # Only the columns the plan reads are loaded, so no other column, of
    # whatever type, can stop the run.
    columns = _columns_read(scopes, metrics, conditions)
    read_nodes = (*scopes.values(), *metrics.values(), *conditions.values())
    text = _text_markers(typed, *read_nodes)
    read, masks = _loadable(table, columns, declared, text)
    frame = _load(read)
    schema = read.schema

    def scope_predicate(node: ir.Expr, schema: pa.Schema) -> pl.Expr:
        # True where a scope is true; a row the scope fails on is left out.
        predicate = to_predicate(node, schema, masks)
        if not ir.can_fail(node, columns=masks):
            return predicate
        return predicate & ~translate(ir.fails(node), schema, masks)

    def expression(node: ir.Node, schema: pa.Schema) -> pl.Expr:
        return translate(node, schema, masks)

    def condition(node: ir.Expr, schema: pa.Schema) -> pl.Expr:
        return to_predicate(node, schema, masks)

    filters = _translated(scopes, scope_predicate, schema, frame, scope_errors)
    scope_of: dict[str, str] = {}
    for key, scope in plan.scopes.items():
        name = names[scope]
        if name in scope_errors:
            # A filter that cannot be computed leaves nothing to compute.
            errors[key] = typecheck.about_where_error(scope_errors[name])
            metrics.pop(key, None)
            conditions.pop(key, None)
        else:
            scope_of[key] = name
    exprs = _translated(metrics, expression, schema, frame, errors)
    predicates = _translated(conditions, condition, schema, frame, errors)
    # A key whose expression fails on one of its rows is an error, as the IR
    # says: a run's own keys never read such a row.
    failable = {
        key: ir.fails(*operands)
        for key, operands in {
            **{key: _operands(metrics[key]) for key in exprs},
            **{key: (conditions[key],) for key in predicates},
        }.items()
        if operands and ir.can_fail(*operands, columns=masks)
    }
    untranslated: dict[str, QuollaraError] = {}
    failures = _translated(failable, expression, schema, frame, untranslated)
    for key, problem in untranslated.items():
        exprs.pop(key, None)
        predicates.pop(key, None)
        errors[key] = problem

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

    # One query per key: collect_all runs them in parallel, and computes
    # what they share, such as a scope's rows, once. If the batch fails, as
    # on an integer overflow, each query is collected on its own.
    limit = plan.failing_rows_limit
    queries = {key: rows(key).select(expr) for key, expr in exprs.items()}
    for key, predicate in predicates.items():
        evidence = _evidence_query(
            rows(key, positions=True), predicate, position, limit
        )
        queries[key] = evidence
    for key, failure in failures.items():
        queries[_FAILS + key] = rows(key).select(failure.any())
    try:
        computed = dict(
            zip(queries, pl.collect_all(list(queries.values())), strict=True)
        )
    except pl.exceptions.PolarsError:
        computed = _one_by_one(queries, in_scope, scope_of, errors)
    for key in failures:
        errors.pop(_FAILS + key, None)
        found = computed.pop(_FAILS + key, None)
        if found is not None and found.item() and key in computed:
            del computed[key]
            # Arithmetic is the only failure of an expression that reads no
            # column whose values can be invalid.
            reads = [n for n in ir.referenced_columns(failable[key]) if n in masks]
            cause = typecheck.arithmetic_failure(failable[key], schema)
            errors[key] = ExecutionError(
                f"column {reads[0]!r} has an invalid value"
                if reads
                else cause or "arithmetic failed on a row",
                error_type=ErrorType.INVALID_DATA,
            )
    positions = {
        key: _evidence_positions(computed[key], position, limit)
        for key in predicates
        if key in computed
    }
    return ComputeResult(
        row_count=table.num_rows,
        values={key: computed[key].item() for key in exprs if key in computed},
        errors=errors,
        failing_rows=(
            InMemoryRows(_failing_rows(table, positions)) if plan.failing_rows else None
        ),
    )


# Queries that find whether a key's expression fails on its rows; no plan
# key starts with a NUL.
_FAILS = "\x00fails:"


def _operands(node: ir.Agg) -> tuple[ir.Expr, ...]:
    """The row expressions an aggregation reads."""
    return tuple(
        value
        for name in node.__dataclass_fields__
        if isinstance(value := getattr(node, name), ir.Expr)
    )


def _one_by_one(
    queries: Mapping[str, pl.LazyFrame],
    scoped: Mapping[str, pl.LazyFrame],
    scope_of: Mapping[str, str],
    errors: dict[str, QuollaraError],
) -> dict[str, pl.DataFrame]:
    """Collects each query on its own, so one failure leaves the others' results.

    Used only after the batch failed, for example on an overflow. Scopes are
    computed first, so a scope that fails is the error of every key it
    limits, as a ``where=`` error.
    """
    failed: dict[str, QuollaraError] = {}
    for name, rows in scoped.items():
        try:
            rows.select(pl.len()).collect()
        except pl.exceptions.PolarsError as exc:
            failed[name] = typecheck.about_where_error(_execution_error(exc))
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


def _execution_error(exc: pl.exceptions.PolarsError) -> ExecutionError:
    # Polars's message can quote the data, so only its class is said. The
    # run logs the message.
    error = ExecutionError(
        f"polars could not compute expression ({type(exc).__name__})"
    )
    error.__cause__ = exc
    return error


def _rows_where(frame: pl.LazyFrame, condition: pl.Expr) -> pl.LazyFrame:
    """Returns the rows where ``condition`` is true; false and null are left out."""
    # Filter on the condition computed as a column, as metrics compute it.
    # Filtering on it directly lets Polars simplify x & ~x to false, which
    # is wrong where x is null.
    keep = arrow.unused_name("_in_scope", frame.collect_schema().names())
    return frame.with_columns(condition.alias(keep)).filter(pl.col(keep)).drop(keep)


def _supported[N: ir.Node](
    nodes: Mapping[str, N], schema: pa.Schema
) -> tuple[dict[str, N], dict[str, QuollaraError]]:
    """Splits nodes into those Polars computes faithfully, and errors for the rest."""
    valid: dict[str, N] = {}
    errors: dict[str, QuollaraError] = {}
    for key, node in nodes.items():
        if (column_error := _column_error(node, schema)) is not None:
            errors[key] = _unsupported(column_error)
            continue
        if (pattern_error := _pattern_error(node)) is not None:
            errors[key] = pattern_error
            continue
        if (literal_error := _literal_error(node)) is not None:
            errors[key] = _unsupported(literal_error)
            continue
        valid[key] = node
    return valid, errors


def _unsupported(message: str, cause: Exception | None = None) -> ExecutionError:
    """Returns the error of a key Polars cannot compute, raised from ``cause``."""
    error = ExecutionError(message, error_type=ErrorType.NOT_SUPPORTED)
    error.__cause__ = cause
    return error


def _translated[N: ir.Node](
    nodes: Mapping[str, N],
    translate: Callable[[N, pa.Schema], pl.Expr],
    schema: pa.Schema,
    frame: pl.LazyFrame,
    errors: dict[str, QuollaraError],
) -> dict[str, pl.Expr]:
    exprs: dict[str, pl.Expr] = {}
    for key, node in nodes.items():
        try:
            expr = translate(node, schema)
        except Exception as exc:
            # A value the checks above let through can still fail to
            # convert, such as a zoned datetime that leaves Python's range
            # in UTC. That is this key's error, not the whole run's.
            # The message leaves out the expression, so a check's metrics
            # share it and its report shows it once, under its definition.
            errors[key] = _unsupported(
                f"polars could not translate the expression ({type(exc).__name__})",
                exc,
            )
            continue
        try:
            frame.select(expr.alias("_")).collect_schema()
        except pl.exceptions.PolarsError as exc:
            # The node passed the core type rules, so this is a bug in the
            # rules or the translation, not in the user's rule.
            error = ExecutionError(
                "internal error: polars rejected a type-checked expression "
                f"({type(exc).__name__})"
            )
            error.__cause__ = exc
            errors[key] = error
        else:
            exprs[key] = expr
    return exprs


def _pattern_error(node: ir.Node) -> ExecutionError | None:
    """Returns the error of a pattern in ``node`` Polars cannot compile, or None."""
    for child in ir.walk(node):
        if isinstance(child, ir.RegexMatch):
            try:
                pl.select(pl.lit("").str.contains(rust_pattern(child.pattern)))
            except pl.exceptions.PolarsError as exc:
                # Why, such as a size limit, is in Polars's message, which
                # the run logs.
                return _unsupported(
                    f"polars cannot compile pattern {child.pattern!r} "
                    f"({type(exc).__name__})",
                    exc,
                )
    return None


def _literal_error(node: ir.Node) -> str | None:
    """Returns why Polars cannot hold a literal in ``node``, or None."""
    # Checked before computing: a decimal of more than 38 digits translates,
    # then makes Polars panic when computed, which no except clause catches.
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
    """Copies each failing row once from the table, with each key's positions in it."""
    # The rows come from the Arrow table, not Polars' output, which would
    # change types, such as string to large_string. Each key's positions are
    # found in the copy by binary search in the sorted union of positions.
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


def _column_error(node: ir.Node, schema: pa.Schema) -> str | None:
    """Names the first column a node reads that Polars cannot load, and why."""
    for name in ir.referenced_columns(node):
        column_type = schema.field(name).type
        if (reason := _unloadable(column_type)) is not None:
            return f"polars cannot load column {name!r} ({column_type}): {reason}"
    return None


def _unloadable(arrow_type: pa.DataType, *, nested: bool = False) -> str | None:
    """Says why Polars cannot load a column of this type, after _loadable."""
    t = arrow_type
    if pa.types.is_run_end_encoded(t):
        if nested:
            return "it decodes run-end encoding only for a whole column"
        return _unloadable(t.value_type)
    if pa.types.is_decimal256(t) and (nested or t.precision > 38):
        return "it holds decimals in 128 bits, so of up to 38 digits"
    if pa.types.is_interval(t):
        return "it has no type for intervals"
    if pa.types.is_union(t):
        return "it has no type for unions"
    if pa.types.is_list_view(t) or pa.types.is_large_list_view(t):
        return "it has no type for list views"
    for child in _children(t):
        if (reason := _unloadable(child, nested=True)) is not None:
            return reason
    return None


def _children(t: pa.DataType) -> list[pa.DataType]:
    """The types a nested or dictionary type holds."""
    if pa.types.is_struct(t):
        return [field.type for field in t.fields]
    if pa.types.is_map(t):
        return [t.key_type, t.item_type]
    if pa.types.is_dictionary(t):
        return [t.value_type]
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        return [t.value_type]
    if pa.types.is_fixed_size_list(t):
        return [t.value_type]
    return []


def _columns_read(*keyed: Mapping[str, ir.Node]) -> list[str]:
    columns = (
        name
        for nodes in keyed
        for node in nodes.values()
        for name in ir.referenced_columns(node)
    )
    return list(dict.fromkeys(columns))


def _text_markers(schema: pa.Schema, *nodes: ir.Node) -> dict[str, tuple[str, ...]]:
    """The text markers of each column read from text that ``nodes`` read.

    They are compared with the text as it is read, so ``"N/A"`` in a number
    column is missing, not invalid.
    """
    found = {}
    for name, markers in ir.column_markers(*nodes).items():
        text = typecheck.text_markers(markers, schema.field(name))
        if text:
            found[name] = text
    return found


def _loadable(
    table: pa.Table,
    columns: list[str],
    declared: Mapping[str, Declared],
    text: Mapping[str, tuple[str, ...]] | None = None,
) -> tuple[pa.Table, dict[str, str]]:
    """Returns the columns as Polars can load them, converted exactly.

    A declared column is read as its type, by Quollara's own rules, with a
    column beside it that is true where a value is invalid. A zoned
    timestamp is relabeled UTC, keeping its instants: Polars refuses to
    compare timestamps in different zones, and cannot parse some, such as
    ``+05:30``; zoned literals are converted to UTC likewise. A run-end
    encoded column is decoded, and a ``decimal256`` of up to 38 digits
    becomes the ``decimal128`` of the same precision and scale.

    Args:
        table: The snapshot's table.
        columns: The columns to load.
        declared: The table's columns read as text, with their types.
        text: For a declared column, the text that marks a missing value.

    Returns:
        The table, and for each declared column, the name of its column of
        invalid values.
    """
    # Selecting keeps the row count, even of no columns.
    loadable = table.select(columns)
    masks: dict[str, str] = {}
    for index, name in enumerate(columns):
        column: pa.Array[Any] | pa.ChunkedArray[Any] = arrow.decoded(
            loadable.column(index)
        )
        if name in declared:
            how = declared[name]
            column, invalid = parse.parse_values(
                column, how.type, exact=how.exact, missing=(text or {}).get(name, ())
            )
            masks[name] = arrow.unused_name(
                f"_invalid_{name}", [*table.column_names, *masks.values()]
            )
            loadable = loadable.append_column(masks[name], invalid)
        target = arrow.as_decimal128(arrow.in_utc(column.type))
        loaded: pa.Field[pa.DataType] = pa.field(name, target)
        if name in declared:
            # Read from text: its markers can be text, which the type check
            # allows here as when the run checked the plan.
            loaded = loaded.with_metadata({FROM_TEXT: b"1"})
        loadable = loadable.set_column(index, loaded, column.cast(target))
    return loadable, masks


def _load(table: pa.Table) -> pl.LazyFrame:
    try:
        # Keep the record batches as separate chunks; merging them would copy
        # the whole table, which matters for paginated and file sources.
        # from_arrow returns a DataFrame for a table; its type also allows Series.
        frame = cast(pl.DataFrame, pl.from_arrow(table, rechunk=False))
    except pl.exceptions.PolarsError as exc:
        raise ExecutionError(
            f"polars could not load the data ({type(exc).__name__})"
        ) from exc
    return frame.lazy()
