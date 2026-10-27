"""The contract between runs and failing-row export destinations.

Results and reports hold no rows. Rows that fail a check's row-level
condition are captured during the run's own read and handed to a
destination the user chose, such as ``qa.export.Memory``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import pyarrow as pa

from quollara.core import arrow
from quollara.core.result import HasCheckId, RunResult


@dataclass(frozen=True, eq=False)
class FailingRows:
    """Rows that failed at least one row-level condition during a run.

    Each failing row is held once, however many conditions it failed.

    Attributes:
        rows: Every row that failed at least one condition, in read order,
            with the dataset's own schema.
        indices: For each key, the positions in ``rows`` of that key's
            failing rows, in read order. Runtimes key by plan key; runs pass
            destinations check IDs, in suite order.
    """

    rows: pa.Table
    indices: Mapping[str, pa.Array[Any]]

    @classmethod
    def none(cls) -> FailingRows:
        """Returns an empty set of failing rows, for runs that captured none."""
        return cls(rows=pa.table({}), indices={})

    @property
    def check_ids(self) -> tuple[str, ...]:
        """The keys that captured rows, in order; check IDs for destinations."""
        return tuple(self.indices)

    @property
    def failed_checks_column(self) -> str:
        """The name of the column :meth:`combined` adds.

        ``failed_checks``, with leading underscores added until it differs
        from the dataset's own columns.
        """
        return arrow.unused_name("failed_checks", self.rows.column_names)

    def combined(self) -> pa.Table:
        """Returns every failing row once, with the checks it failed.

        Returns:
            The dataset's columns, plus a column listing the keys (check
            IDs) each row failed, in order, named :attr:`failed_checks_column`.
        """
        reasons: list[list[str]] = [[] for _ in range(self.rows.num_rows)]
        for check_id, indices in self.indices.items():
            for index in indices.to_pylist():
                if index is not None:  # never null: every captured row is in rows
                    reasons[index].append(check_id)
        checks = pa.array(reasons, pa.list_(pa.string()))
        return self.rows.append_column(self.failed_checks_column, checks)

    def for_check(self, check: str | HasCheckId) -> pa.Table:
        """Returns one check's failing rows, with the dataset's own schema.

        Args:
            check: A check ID, such as ``"not_null:order_id"`` or the
                ``name=`` given to the check, or the rule object itself.

        Returns:
            The check's failing rows, in read order.

        Raises:
            KeyError: If the run did not look for the check's failing rows:
                it is not in the run, has no row-level condition, or
                errored. A check whose rows all passed gives an empty table.
        """
        check_id = check if isinstance(check, str) else check.check_id
        if check_id not in self.indices:
            exported = ", ".join(repr(c) for c in self.indices) or "none"
            raise KeyError(
                f"no failing rows were exported for check {check_id!r}: it is "
                "not in the run, has no row-level condition, or errored; "
                f"checks with exported rows: {exported}"
            )
        return arrow.take(self.rows, self.indices[check_id])


class CapturedRows(Protocol):
    """The failing rows a runtime captured, transferable while it holds the read.

    A runtime that reads into memory has them already (:class:`InMemoryRows`);
    one that reads in place transfers them only when asked, at export.

    Counts describe successfully captured rows, keyed by plan key, including
    zero counts. Selection errors belong to the compute result; transfer
    errors belong to export and must not discard completed check outcomes.
    """

    @property
    def counts(self) -> Mapping[str, int]:
        """The number of captured rows per successful condition."""
        ...

    def materialize(self) -> FailingRows:
        """Transfers the captured rows, preserving their schema and memberships.

        Returns:
            Captured rows keyed by the same plan keys as ``counts``.

        Raises:
            ExportError: If transfer fails or execution has been released.
        """
        ...


@dataclass(frozen=True, slots=True)
class InMemoryRows:
    """Captured rows that are already in memory, such as a snapshot's.

    Attributes:
        rows: The captured rows, keyed by plan key.
    """

    rows: FailingRows

    @property
    def counts(self) -> Mapping[str, int]:
        """The number of captured rows per condition: its number of indices."""
        return {key: len(indices) for key, indices in self.rows.indices.items()}

    def materialize(self) -> FailingRows:
        """Returns the rows; there is nothing to transfer."""
        return self.rows


class FailingRowDestination(Protocol):
    """Where a run sends the rows that failed its checks."""

    @property
    def location(self) -> str:
        """Where the most recent run's rows are kept.

        Recorded in ``RunResult.failing_rows`` once a run's rows are kept: for
        example ``"memory"``, a file's path, or a dataset partition's URI.
        """
        ...

    @property
    def limit(self) -> int | None:
        """The most rows to keep per check, in read order; None keeps all."""
        ...

    def receive(self, result: RunResult, failing: FailingRows) -> Mapping[str, str]:
        """Keeps a run's failing rows, keyed by check ID.

        Args:
            result: The run's result so far, for provenance. Its finish time
                and export outcome are final only after this method returns,
                so keep stable fields, such as ``run_id``, not the report.
            failing: The rows, with indices keyed by check ID in suite order.

        Returns:
            The columns not kept, because the destination cannot hold them,
            with why; empty if every column was kept.

        Raises:
            ExportError: If the rows cannot be kept. The message describes
                the problem; the runner adds the location.
        """
        ...
