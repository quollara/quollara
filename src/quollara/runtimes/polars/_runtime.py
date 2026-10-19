"""The Polars runtime."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, cast

import polars as pl
import polars.selectors as cs
import pyarrow as pa
import pyarrow.compute as pc

from quollara.core import arrow, ir, typecheck
from quollara.core.dataset import Dataset
from quollara.core.errors import ExecutionError, IRTypeError, QuollaraError, SourceError
from quollara.core.export import FailingRows
from quollara.core.runtime import ComputeResult, Plan
from quollara.runtimes.polars._translate import can_translate, to_polars, to_predicate


class PolarsRuntime:
    """Computes metrics in memory with Polars.

    Type-checks every metric against the dataset's schema before any data is
    loaded, reads the whole dataset into Polars, and computes all valid
    metrics in a single pass, together with any failing rows the plan asks
    for.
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

    def compute(self, dataset: Dataset, plan: Plan) -> ComputeResult:
        """Computes every metric in the plan in a single pass.

        Before any data is loaded, each metric is type-checked against the
        dataset's Arrow schema with :func:`quollara.core.typecheck.check`, and
        each failing-row condition with
        :func:`quollara.core.typecheck.check_predicate`; both are also checked
        for nodes this runtime cannot translate. One that fails is reported in
        ``ComputeResult.errors``, and the others are still computed.

        Failing rows are found by position in Polars, then copied from the
        Arrow table that was read, so they keep the dataset's exact schema
        and values. Polars' own output would change types, for example
        ``string`` to ``large_string``.

        Args:
            dataset: The dataset to read.
            plan: The metrics to compute and failing rows to capture.

        Returns:
            The row count, a value or an error for every metric key, and the
            failing rows or an error for every condition key.

        Raises:
            SourceError: If the dataset cannot be read.
            ExecutionError: If Polars cannot load the data or compute the
                checked metrics.
        """
        reader = _reading(dataset, dataset.read)
        metrics, errors = _checked(plan.metrics, reader.schema, typecheck.check)
        conditions, condition_errors = _checked(
            plan.failing_rows, reader.schema, typecheck.check_predicate
        )
        errors.update(condition_errors)
        table = _reading(dataset, reader.read_all)
        frame = _load(dataset, table)

        exprs = _translated(metrics, to_polars, frame, errors)
        predicates = _translated(conditions, to_predicate, frame, errors)

        # Results are read back by position: the row count first, then the
        # metrics in plan order. The aliases only make output names unique,
        # which Polars requires.
        selection = [pl.len()]
        selection += [expr.alias(f"_m{i}") for i, expr in enumerate(exprs.values())]
        position = _unused_name("_position", table.column_names)
        indexed = frame.with_row_index(position)
        queries = [frame.select(selection)]
        for predicate in predicates.values():
            matching = indexed.filter(predicate).select(position)
            if plan.failing_rows_limit is not None:
                matching = matching.head(plan.failing_rows_limit)
            queries.append(matching)
        try:
            computed, *matches = pl.collect_all(queries)
        except pl.exceptions.PolarsError as exc:
            raise ExecutionError(f"polars could not compute the plan: {exc}") from exc

        row_count, *metric_values = computed.row(0)
        positions = {
            key: match[position].to_arrow()
            for key, match in zip(predicates, matches, strict=True)
        }
        return ComputeResult(
            row_count=row_count,
            values=dict(zip(exprs, metric_values, strict=True)),
            errors=errors,
            failing_rows=_failing_rows(table, positions) if plan.failing_rows else None,
        )


def _reading[T](dataset: Dataset, read: Callable[[], T]) -> T:
    try:
        return read()
    except QuollaraError:
        raise
    except Exception as exc:
        raise SourceError(f"could not read dataset {dataset.name!r}: {exc}") from exc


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
    """Copies each failing row once from the table that was read."""
    if positions:
        union = pc.unique(pa.concat_arrays(list(positions.values()))).sort()
    else:
        union = pa.array([], pa.uint32())
    return FailingRows(
        rows=arrow.take(table, union),
        indices={key: pc.index_in(p, value_set=union) for key, p in positions.items()},
    )


def _load(dataset: Dataset, table: pa.Table) -> pl.LazyFrame:
    try:
        # Keep the record batches as separate chunks; merging them would copy
        # the whole dataset, which matters for paginated and file sources.
        # from_arrow returns a DataFrame for a table; its type also allows Series.
        frame = cast(pl.DataFrame, pl.from_arrow(table, rechunk=False))
        # Polars refuses to compare timestamps in different time zones, even
        # though they are instants. Converting every zoned column to UTC, and
        # zoned literals likewise, keeps comparisons and results correct.
        return frame.lazy().with_columns(
            cs.datetime(time_zone="*").dt.convert_time_zone("UTC")
        )
    except pl.exceptions.PolarsError as exc:
        raise ExecutionError(
            f"polars could not load dataset {dataset.name!r}: {exc}"
        ) from exc
