"""The Polars runtime."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, cast

import polars as pl
import polars.selectors as cs
import pyarrow as pa
import pyarrow.compute as pc

from quollara.core import arrow, ir, typecheck
from quollara.core.errors import ExecutionError, IRTypeError
from quollara.core.export import FailingRows
from quollara.core.runtime import ComputeResult, Plan
from quollara.runtimes.polars._translate import can_translate, to_polars, to_predicate


class PolarsRuntime:
    """Computes metrics in memory with Polars.

    Type-checks every metric against the table's schema before any data is
    loaded, loads the table into Polars without copying it, and computes all
    valid metrics in a single pass, together with any failing rows the plan
    asks for.
    """

    @property
    def name(self) -> str:
        """Runtime name, recorded in run results."""
        return "polars"

    def supports(self, node_type: type[ir.Node]) -> bool:
        """Reports whether this runtime can execute a kind of IR node.

        Args:
            node_type: The IR node class to check.

        Returns:
            True if a Polars translation is registered for the node type.
        """
        return can_translate(node_type)

    def compute(self, table: pa.Table, plan: Plan) -> ComputeResult:
        """Computes every metric in the plan in a single pass.

        Before any data is loaded, each metric is type-checked against the
        table's schema with :func:`quollara.core.typecheck.check`, and
        each failing-row condition with
        :func:`quollara.core.typecheck.check_predicate`; both are also checked
        for nodes this runtime cannot translate. One that fails is reported in
        ``ComputeResult.errors``, and the others are still computed.

        A scoped metric is computed on the table filtered by its scope, in the
        same ``collect_all`` as the others, one filtered frame per distinct
        scope. A scoped condition is evaluated on its filtered rows too, so
        expressions that depend on other rows, such as ``is_duplicated``, see
        only the rows in scope. Each scope is checked with
        :func:`quollara.core.typecheck.check_scope`; a scope that fails is the
        error of every key it limits.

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
            ExecutionError: If Polars cannot load the data or compute the
                checked metrics.
        """
        # Each distinct scope is checked once, under a name of its own.
        names = {
            scope: f"_s{i}"
            for i, scope in enumerate(dict.fromkeys(plan.scopes.values()))
        }
        scopes, scope_errors = _checked(
            {name: scope for scope, name in names.items()},
            table.schema,
            typecheck.check_scope,
        )
        metrics, errors = _checked(plan.metrics, table.schema, typecheck.check)
        conditions, condition_errors = _checked(
            plan.failing_rows, table.schema, typecheck.check_predicate
        )
        errors.update(condition_errors)
        frame = _load(table)

        filters = _translated(scopes, to_predicate, frame, scope_errors)
        scope_of: dict[str, str] = {}
        for key, scope in plan.scopes.items():
            name = names[scope]
            if name in scope_errors:
                # A filter that cannot be computed leaves nothing to compute.
                errors[key] = _about_where(scope_errors[name])
                metrics.pop(key, None)
                conditions.pop(key, None)
            else:
                scope_of[key] = name
        exprs = _translated(metrics, to_polars, frame, errors)
        predicates = _translated(conditions, to_predicate, frame, errors)

        # One query per distinct scope; the unscoped one comes first and also
        # counts the table's rows. Results are read back by position, and the
        # aliases only make output names unique, which Polars requires.
        groups: dict[str | None, dict[str, pl.Expr]] = {None: {}}
        for key, expr in exprs.items():
            groups.setdefault(scope_of.get(key), {})[key] = expr
        queries = []
        for group_scope, group in groups.items():
            selection = [expr.alias(f"_m{i}") for i, expr in enumerate(group.values())]
            if group_scope is None:
                queries.append(frame.select([pl.len(), *selection]))
            else:
                scoped = _rows_where(frame, filters[group_scope])
                queries.append(scoped.select(selection))
        position = _unused_name("_position", table.column_names)
        indexed = frame.with_row_index(position)
        for key, predicate in predicates.items():
            rows = indexed
            if key in scope_of:
                rows = _rows_where(indexed, filters[scope_of[key]])
            matching = _rows_where(rows, predicate).select(position)
            if plan.failing_rows_limit is not None:
                matching = matching.head(plan.failing_rows_limit)
            queries.append(matching)
        try:
            computed = pl.collect_all(queries)
        except pl.exceptions.PolarsError as exc:
            raise ExecutionError(f"polars could not compute the plan: {exc}") from exc

        aggregated, matches = computed[: len(groups)], computed[len(groups) :]
        row_count, *_ = aggregated[0].row(0)
        values: dict[str, Any] = {}
        for (group_scope, group), result in zip(
            groups.items(), aggregated, strict=True
        ):
            row = result.row(0)[1:] if group_scope is None else result.row(0)
            values.update(zip(group, row, strict=True))
        positions = {
            key: match[position].to_arrow()
            for key, match in zip(predicates, matches, strict=True)
        }
        return ComputeResult(
            row_count=row_count,
            values={key: values[key] for key in exprs},
            errors=errors,
            failing_rows=_failing_rows(table, positions) if plan.failing_rows else None,
        )


def _rows_where(frame: pl.LazyFrame, condition: pl.Expr) -> pl.LazyFrame:
    """The rows where a condition is true; false and null are left out.

    Scopes and failing-row conditions both select rows this way. The
    condition is computed as a column before filtering on it, as metrics
    compute it. Filtering on the condition directly lets Polars' expression
    simplification rewrite ``x & ~x`` as ``false``, which is wrong where
    ``x`` is null, so the rows captured would not match the count
    (acceptance finding B6).
    """
    keep = _unused_name("_in_scope", frame.collect_schema().names())
    return frame.with_columns(condition.alias(keep)).filter(pl.col(keep)).drop(keep)


def _about_where(message: str) -> str:
    # Messages from the type rules already name where=; others don't.
    return message if message.startswith("where=") else f"where=: {message}"


def _checked[N: ir.Node](
    nodes: Mapping[str, N],
    schema: pa.Schema,
    type_check: Callable[[N, pa.Schema], object],
) -> tuple[dict[str, N], dict[str, str]]:
    valid: dict[str, N] = {}
    errors: dict[str, str] = {}
    for key, node in nodes.items():
        try:
            type_check(node, schema)
        except IRTypeError as exc:
            errors[key] = str(exc)
            continue
        except Exception as exc:
            # A plan built by hand can hold anything that is not IR; that is
            # this key's error, not the whole run's (D10).
            errors[key] = f"could not type-check: {type(exc).__name__}: {exc}"
            continue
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
        valid[key] = node
    return valid, errors


def _translated[N: ir.Node](
    nodes: Mapping[str, N],
    translate: Callable[[N], pl.Expr],
    frame: pl.LazyFrame,
    errors: dict[str, str],
) -> dict[str, pl.Expr]:
    exprs: dict[str, pl.Expr] = {}
    for key, node in nodes.items():
        expr = translate(node)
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


def _unused_name(name: str, taken: list[str]) -> str:
    while name in taken:
        name = f"_{name}"
    return name


def _failing_rows(
    table: pa.Table, positions: Mapping[str, pa.Array[Any]]
) -> FailingRows:
    """Copies each failing row once from the snapshot's table."""
    if positions:
        union = pc.unique(pa.concat_arrays(list(positions.values()))).sort()
    else:
        union = pa.array([], pa.uint32())
    return FailingRows(
        rows=arrow.take(table, union),
        indices={key: pc.index_in(p, value_set=union) for key, p in positions.items()},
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
