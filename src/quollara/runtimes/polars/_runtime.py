"""The Polars runtime."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

import polars as pl
import polars.selectors as cs
import pyarrow as pa

from quollara.core import ir, typecheck
from quollara.core.dataset import Dataset
from quollara.core.errors import ExecutionError, IRTypeError, QuollaraError, SourceError
from quollara.core.runtime import ComputeResult, Plan
from quollara.runtimes.polars._translate import can_translate, to_polars


class PolarsRuntime:
    """Computes metrics in memory with Polars.

    Type-checks every metric against the dataset's schema before any data is
    loaded, reads the whole dataset into Polars, and computes all valid
    metrics in a single pass.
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
        dataset's Arrow schema with :func:`quollara.core.typecheck.check` and
        checked for nodes this runtime cannot translate. A metric that fails
        is reported in ``ComputeResult.errors``, and the others are still
        computed.

        Args:
            dataset: The dataset to read.
            plan: The metrics to compute.

        Returns:
            The row count, plus a value or an error for every metric key.

        Raises:
            SourceError: If the dataset cannot be read.
            ExecutionError: If Polars cannot load the data or compute the
                checked metrics.
        """
        reader = _reading(dataset, dataset.read)
        metrics, errors = _checked(plan, reader.schema)
        frame = _load(dataset, _reading(dataset, reader.read_all))

        exprs: dict[str, pl.Expr] = {}
        for key, metric in metrics.items():
            expr = to_polars(metric)
            try:
                frame.select(expr.alias("_")).collect_schema()
            except pl.exceptions.PolarsError as exc:
                # The metric passed the core type rules, so this is a bug in
                # the rules or the translation, not in the user's rule.
                first_line = str(exc).splitlines()[0]
                errors[key] = (
                    "internal error: polars rejected a type-checked metric: "
                    f"{first_line}"
                )
            else:
                exprs[key] = expr

        # Results are read back by position: the row count first, then the
        # metrics in plan order. The aliases only make output names unique,
        # which Polars requires.
        selection = [pl.len()]
        selection += [expr.alias(f"_m{i}") for i, expr in enumerate(exprs.values())]
        try:
            row_count, *metric_values = frame.select(selection).collect().row(0)
        except pl.exceptions.PolarsError as exc:
            raise ExecutionError(f"polars could not compute the plan: {exc}") from exc

        values = dict(zip(exprs, metric_values, strict=True))
        return ComputeResult(row_count=row_count, values=values, errors=errors)


def _reading[T](dataset: Dataset, read: Callable[[], T]) -> T:
    try:
        return read()
    except QuollaraError:
        raise
    except Exception as exc:
        raise SourceError(f"could not read dataset {dataset.name!r}: {exc}") from exc


def _checked(plan: Plan, schema: pa.Schema) -> tuple[dict[str, ir.Agg], dict[str, str]]:
    metrics: dict[str, ir.Agg] = {}
    errors: dict[str, str] = {}
    for key, metric in plan.metrics.items():
        try:
            typecheck.check(metric, schema)
        except IRTypeError as exc:
            errors[key] = str(exc)
            continue
        unsupported = next(
            (n for n in ir.walk(metric) if not can_translate(type(n))), None
        )
        if unsupported is not None:
            name = type(unsupported).__name__
            errors[key] = f"polars runtime does not support IR node {name!r}"
            continue
        if (pattern_error := _pattern_error(metric)) is not None:
            errors[key] = pattern_error
            continue
        metrics[key] = metric
    return metrics, errors


def _pattern_error(metric: ir.Agg) -> str | None:
    """Compiles each pattern with Polars' regex engine before computing.

    Patterns are already limited to a portable subset, but an engine may
    still reject one, for example Rust's regex engine rejects a{,3}.
    """
    for node in ir.walk(metric):
        if isinstance(node, ir.RegexMatch):
            try:
                pl.select(pl.lit("").str.contains(node.pattern))
            except pl.exceptions.PolarsError as exc:
                reason = str(exc).strip().splitlines()[-1].strip()
                return f"polars cannot compile pattern {node.pattern!r}: {reason}"
    return None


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
