"""The execution contract between the runner and runtimes."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol

import pyarrow as pa

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.export import FailingRows
from quollara.core.result import SnapshotInfo


@dataclass(frozen=True, slots=True)
class Plan:
    """What to compute against one dataset.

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


class Execution(Protocol):
    """A runtime's hold on one read of a dataset, for one run.

    It exists only inside the ``with`` block of :meth:`Runtime.bind`.
    Everything it computes, failing rows included, stays valid until that
    block ends, so the runner exports failing rows inside it.
    """

    @property
    def snapshot(self) -> SnapshotInfo:
        """What was read: where the data came from, and when."""
        ...

    @property
    def schema(self) -> pa.Schema:
        """The columns of what was read, as Arrow types.

        The runner type-checks the plan against this schema with
        :func:`quollara.core.typecheck.check_plan` before calling
        :meth:`compute`, so type errors are identical on every runtime.
        """
        ...

    def compute(self, plan: Plan) -> ComputeResult:
        """Computes every metric in the plan, ideally in a single pass.

        Every metric, condition, and scope in the plan has passed
        :func:`quollara.core.typecheck.check_plan` for :attr:`schema`, so
        runtimes do not type-check. A runtime still reports, per key, what
        it cannot compute faithfully: a node it cannot translate, a pattern
        its engine rejects, a value it cannot hold, or a failure while
        computing. Such a key is reported in ``ComputeResult.errors`` and
        does not affect the others.

        Failing rows requested by the plan are captured from the same read,
        with the dataset's own schema, each row held once. A scoped metric or
        condition is computed on the rows where its scope is true, as
        ``Plan.scopes`` describes; a scope that cannot be computed is the
        error of every key it limits.

        Args:
            plan: The metrics to compute.

        Returns:
            The row count, plus a value or an error for every metric key.

        Raises:
            ExecutionError: If the runtime fails as a whole.
        """
        ...


class Runtime(Protocol):
    """An execution engine that computes metrics on a dataset.

    The runtime decides how a dataset is read: it accepts some of the ways a
    dataset can be read, such as taking a snapshot of it, and refuses the
    others before reading anything. The source still does the reading.
    """

    @property
    def name(self) -> str:
        """Runtime name, recorded in run results."""
        ...

    def bind(self, dataset: Dataset) -> AbstractContextManager[Execution]:
        """Chooses how to read the dataset, without reading anything.

        Entering the returned context reads the data and yields the
        :class:`Execution` that computes on it. Leaving it releases what the
        runtime holds.

        Args:
            dataset: The dataset a suite checks.

        Returns:
            A context that reads the dataset on entering. Entering raises
            ``SourceError`` if the data cannot be read, or ``ExecutionError``
            if the runtime fails as a whole.

        Raises:
            UnsupportedDatasetError: If the runtime accepts none of the ways
                the dataset can be read. The message names the dataset and
                what the runtime reads.
        """
        ...
