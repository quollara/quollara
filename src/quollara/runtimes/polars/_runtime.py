"""The Polars runtime."""

from __future__ import annotations

from typing import cast

import polars as pl

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.errors import ExecutionError, QuollaraError, SourceError
from quollara.core.runtime import ComputeResult, Plan
from quollara.runtimes.polars._translate import can_translate, to_polars

_ROWS = "_rows"
_BOOLEAN_DTYPES = (pl.Boolean, pl.Null)  # an all-null column is a valid predicate


class _InvalidMetricError(Exception):
    """A metric cannot be computed against this dataset."""


class PolarsRuntime:
    """Computes metrics in memory with Polars.

    Reads the whole dataset into a Polars DataFrame, validates every metric
    against its schema, and computes all valid metrics in a single pass.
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

        Each metric is validated first: its nodes must be supported, its
        columns must exist, and boolean operands must be boolean. A metric
        that fails validation is reported in ``ComputeResult.errors`` and the
        others are still computed.

        Args:
            dataset: The dataset to read.
            plan: The metrics to compute.

        Returns:
            The row count, plus a value or an error for every metric key.

        Raises:
            SourceError: If the dataset cannot be read.
            ExecutionError: If Polars cannot load the data or compute the
                validated metrics.
        """
        frame = _load(dataset)
        columns = frame.collect_schema().names()
        exprs: dict[str, pl.Expr] = {}
        errors: dict[str, str] = {}
        for key, metric in plan.metrics.items():
            try:
                exprs[key] = _validated(metric, frame, columns)
            except _InvalidMetricError as exc:
                errors[key] = str(exc)

        # Internal aliases keep metric keys from colliding with column names.
        aliases: dict[str, str] = {}
        selection = [pl.len().alias(_ROWS)]
        for index, (key, expr) in enumerate(exprs.items()):
            aliases[f"_m{index}"] = key
            selection.append(expr.alias(f"_m{index}"))
        try:
            row = frame.select(selection).collect().row(0, named=True)
        except pl.exceptions.PolarsError as exc:
            raise ExecutionError(f"polars could not compute the plan: {exc}") from exc

        values = {key: row[alias] for alias, key in aliases.items()}
        return ComputeResult(row_count=row[_ROWS], values=values, errors=errors)


def _load(dataset: Dataset) -> pl.LazyFrame:
    try:
        table = dataset.read().read_all()
    except QuollaraError:
        raise
    except Exception as exc:
        raise SourceError(f"could not read dataset {dataset.name!r}: {exc}") from exc
    try:
        # Keep the record batches as separate chunks; merging them would copy
        # the whole dataset, which matters for paginated and file sources.
        # from_arrow returns a DataFrame for a table; its type also allows Series.
        frame = cast(pl.DataFrame, pl.from_arrow(table, rechunk=False))
        return frame.lazy()
    except pl.exceptions.PolarsError as exc:
        raise ExecutionError(
            f"polars could not load dataset {dataset.name!r}: {exc}"
        ) from exc


def _validated(metric: ir.Agg, frame: pl.LazyFrame, columns: list[str]) -> pl.Expr:
    nodes = list(ir.walk(metric))
    unsupported = [n for n in nodes if not can_translate(type(n))]
    if unsupported:
        name = type(unsupported[0]).__name__
        raise _InvalidMetricError(f"polars runtime does not support IR node {name!r}")

    missing = [c for c in ir.referenced_columns(metric) if c not in columns]
    if missing:
        names = ", ".join(repr(c) for c in missing)
        noun = "column" if len(missing) == 1 else "columns"
        raise _InvalidMetricError(f"{noun} {names} not found")

    # Polars applies ~, & and | bitwise to integers instead of failing, so
    # boolean operands are checked before anything is computed. Innermost
    # nodes go first, so the message points at the operand that is wrong.
    for node in reversed(nodes):
        for operand in _boolean_operands(node):
            dtype = _dtype(frame, to_polars(operand))
            if dtype not in _BOOLEAN_DTYPES:
                raise _InvalidMetricError(f"expected a boolean expression, got {dtype}")

    expr = to_polars(metric)
    _dtype(frame, expr)  # surfaces any other error before computing
    return expr


def _boolean_operands(node: ir.Node) -> tuple[ir.Expr, ...]:
    match node:
        case ir.Not(operand):
            return (operand,)
        case ir.And(left, right) | ir.Or(left, right):
            return (left, right)
        case ir.CountWhere(predicate):
            return (predicate,)
        case _:
            return ()


def _dtype(frame: pl.LazyFrame, expr: pl.Expr) -> pl.DataType:
    try:
        return frame.select(expr.alias("_")).collect_schema()["_"]
    except pl.exceptions.PolarsError as exc:
        raise _InvalidMetricError(str(exc).splitlines()[0]) from exc
