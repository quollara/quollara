"""The execution contract between the runner and runtimes."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import pyarrow as pa

from quollara.core import ir
from quollara.core.capture import CapturedRows
from quollara.core.dataset import Dataset
from quollara.core.errors import QuollaraError
from quollara.core.result import SourceInfo


@dataclass(frozen=True, slots=True)
class InvalidValues:
    """What a valid value of a column is, for a column whose values can be invalid.

    Reading an invalid value fails on its row, as ``ir.fails`` says: the
    row is invalid for every check that reads it.

    Attributes:
        expected: What a valid value is, as messages say it, such as
            ``"a valid int64"``.
        helps: What helps when a value is not, as a sentence; None for the
            general advice to fix the data.
    """

    expected: str
    helps: str | None = None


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
            rows where its scope is true, so rows where the scope is false,
            null, or fails are left out, even for expressions that depend on
            other rows, such as ``is_duplicated``. Failing-row positions
            still refer to the whole table.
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
    ``failing_rows.counts`` or ``errors``.

    Attributes:
        row_count: The number of rows read: the table's, or those the run's
            ``where=`` selects.
        values: Computed metric values by key, as plain Python scalars
            (``int``, ``float``, ``str``, ``bool``, ``None``, and the like),
            never engine-specific types.
        errors: Why a metric or condition could not be computed, by key: a
            ``QuollaraError`` in Quollara's words, with its type, the
            engine's code and details, raised from the engine's or library's
            own error, if any, which the run logs.
        failing_rows: The captured failing rows, by plan key, which
            ``materialize()`` gives in the table's own schema while the
            binding is held. Their counts describe capture, not transfer: a
            failed transfer keeps the metrics. None if the plan asked for
            none.
    """

    row_count: int
    values: Mapping[str, Any] = field(default_factory=dict)
    errors: Mapping[str, QuollaraError] = field(default_factory=dict)
    failing_rows: CapturedRows | None = None

    def __post_init__(self) -> None:
        """Rejects keys that were both computed and failed.

        Raises:
            ValueError: If a key appears in ``errors`` and also in ``values``
                or the captured rows' counts.
        """
        rows = self.failing_rows
        captured = rows.counts.keys() if rows is not None else set()
        overlap = (self.values.keys() | captured) & self.errors.keys()
        if overlap:
            raise ValueError(f"keys both computed and failed: {sorted(overlap)}")


class Execution(Protocol):
    """A runtime's hold on one read of a dataset, for one run.

    It exists only inside the ``with`` block of :meth:`Runtime.bind`.
    Everything it computes, failing rows included, stays valid until that
    block ends, so the runner transfers failing rows inside it.
    """

    @property
    def source(self) -> SourceInfo:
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

    @property
    def invalid_values(self) -> Mapping[str, InvalidValues]:
        """The columns whose values can be invalid, with what a valid value is.

        Such as a file's columns read as text with a declared type. Reading
        an invalid value fails on its row, so a runtime computes ``ir.fails``
        true there, and the run counts the row as invalid for the checks that
        read it. Empty when every value is valid.
        """
        ...

    def compute(self, plan: Plan) -> ComputeResult:
        """Computes every metric and failing-row condition in a plan.

        The plan has passed :func:`quollara.core.typecheck.check_plan` for
        :attr:`schema`, so a runtime does not type-check. It computes each
        key exactly as the IR defines it, or reports that key's error in
        ``ComputeResult.errors``, such as a node it cannot translate or a
        value it cannot hold, without affecting the other keys. The error's
        message never quotes another library's or the engine's text, which
        can quote the data: its ``__cause__`` holds that. A scoped key
        is computed on its scope's rows alone, leaving out the rows its
        scope fails on, and a scope that cannot be computed at all is the
        error of every key it limits. A key whose expression fails on one of
        its rows, as an ``add`` that overflows does, is an error: a run
        scopes its keys so that they never read such a row, and counts them
        with ``ir.fails``. Failing rows come from the same read, each row
        once, in the dataset's own schema.

        Args:
            plan: The metrics to compute.

        Returns:
            The row count, plus a value or an error for every metric key.

        Raises:
            ExecutionError: If the runtime fails as a whole.
        """
        ...


@runtime_checkable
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

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        """Chooses how to read the dataset, without reading anything.

        Entering the returned context reads the data and yields the
        :class:`Execution` that computes on it. Leaving it releases what the
        runtime holds.

        Args:
            dataset: The dataset a suite checks.
            where: The condition that selects the rows to read, or None for
                every row. The execution then holds only the rows where it is
                true, as if the dataset held nothing else: rows where it is
                false or null are left out. It never reads another row's
                values (no ``is_duplicated``) and never fails on a row (no
                ``add``). The runtime checks it against the schema with
                :func:`quollara.core.typecheck.check_rows`.

        Returns:
            A context that reads the dataset on entering. Entering raises
            ``SourceError`` if the data cannot be read, including when the
            condition cannot be applied, or ``ExecutionError`` if the
            runtime fails as a whole.

        Raises:
            UnsupportedDatasetError: If the runtime accepts none of the ways
                the dataset can be read. The message names the dataset and
                what the runtime reads.
        """
        ...
