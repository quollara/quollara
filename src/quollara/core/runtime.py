"""The execution contract between the runner and runtimes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import pyarrow as pa

from quollara.core import ir
from quollara.core.export import FailingRows


@dataclass(frozen=True, slots=True)
class Plan:
    """What to compute against one table.

    Attributes:
        metrics: Aggregations to compute, by key. Keys are opaque to runtimes;
            the runner namespaces them per check.
        failing_rows: Row-level conditions whose matching rows to capture, by
            key. A row matches where the condition is true; null does not
            match. Empty unless the user asked for failing rows.
        failing_rows_limit: The most rows to capture per condition, in read
            order; None captures every matching row.
        scopes: For metrics and conditions computed on a subset of the
            table, by key: the condition that selects the subset. A scoped
            metric or condition is computed as if the table held only the
            rows where its scope is true, so rows where the scope is false
            or null are left out, even for expressions that depend on other
            rows, such as ``is_duplicated``. Failing-row positions still
            refer to the whole table.
    """

    metrics: Mapping[str, ir.Agg]
    failing_rows: Mapping[str, ir.Expr] = field(default_factory=dict)
    failing_rows_limit: int | None = None
    scopes: Mapping[str, ir.Expr] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validates the keys and the limit.

        Raises:
            ValueError: If a key is both a metric and a condition, a scope's
                key is neither, or the limit is negative.
        """
        overlap = self.metrics.keys() & self.failing_rows.keys()
        if overlap:
            raise ValueError(
                f"keys are both metrics and failing-row conditions: {sorted(overlap)}"
            )
        unknown = self.scopes.keys() - self.metrics.keys() - self.failing_rows.keys()
        if unknown:
            raise ValueError(
                f"scopes name keys that are neither metrics nor conditions: "
                f"{sorted(unknown)}"
            )
        if self.failing_rows_limit is not None and self.failing_rows_limit < 0:
            raise ValueError("failing_rows_limit must not be negative")


@dataclass(frozen=True, slots=True)
class ComputeResult:
    """What a runtime computed for a plan.

    Every metric key in the plan appears in exactly one of ``values`` or
    ``errors``, and every failing-row key in exactly one of
    ``failing_rows.indices`` or ``errors``.

    Attributes:
        row_count: The total number of rows in the table.
        values: Computed metric values by key, as plain Python scalars
            (``int``, ``float``, ``str``, ``bool``, ``None``, and the like),
            never engine-specific types.
        errors: Messages for metrics or conditions that could not be
            computed, by key.
        failing_rows: The captured failing rows, with indices keyed by plan
            key and rows in the table's own schema. None if the plan asked
            for none.
    """

    row_count: int
    values: Mapping[str, Any] = field(default_factory=dict)
    errors: Mapping[str, str] = field(default_factory=dict)
    failing_rows: FailingRows | None = None

    def __post_init__(self) -> None:
        """Rejects keys that were both computed and failed.

        Raises:
            ValueError: If a key appears in ``errors`` and also in ``values``
                or ``failing_rows.indices``.
        """
        captured = self.failing_rows.indices.keys() if self.failing_rows else set()
        overlap = (self.values.keys() | captured) & self.errors.keys()
        if overlap:
            raise ValueError(f"keys both computed and failed: {sorted(overlap)}")


class Runtime(Protocol):
    """An execution engine that computes metrics on a table.

    Runtimes never read data: the runner takes a snapshot of the dataset and
    hands its table to the runtime, so reading errors never reach a runtime.
    """

    @property
    def name(self) -> str:
        """Runtime name, recorded in run results."""
        ...

    def supports(self, node_type: type[ir.Node]) -> bool:
        """Reports whether this runtime can execute a kind of IR node.

        The runner checks every node in a check's metrics before running it,
        so an unsupported rule fails with a clear error.

        Args:
            node_type: The IR node class to check.

        Returns:
            True if the runtime can translate nodes of this type.
        """
        ...

    def compute(self, table: pa.Table, plan: Plan) -> ComputeResult:
        """Computes every metric in the plan, ideally in a single pass.

        Failing rows requested by the plan are captured from the same table,
        with its own schema, each row held once. Conditions are type-checked
        with :func:`quollara.core.typecheck.check_predicate`.

        A scoped metric or condition is computed on the rows where its scope
        is true, as ``Plan.scopes`` describes. Scopes are type-checked with
        :func:`quollara.core.typecheck.check_scope`; a scope that cannot be
        computed is the error of every key it limits.

        Every metric must first be type-checked against the table's schema
        with :func:`quollara.core.typecheck.check`. A metric that fails,
        or that cannot be computed for another reason, is reported in
        ``ComputeResult.errors`` and does not affect the other metrics. Type
        errors are reported with the checker's message, so they are identical
        on every runtime.

        Args:
            table: The complete data of one snapshot.
            plan: The metrics to compute.

        Returns:
            The row count, plus a value or an error for every metric key.

        Raises:
            ExecutionError: If the runtime fails as a whole.
        """
        ...
