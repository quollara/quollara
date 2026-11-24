"""The failing-row capture contract shared by every runtime.

Rows stay outside results and reports, and are transferred only on request.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import pyarrow as pa

from quollara.core import arrow
from quollara.core.result import HasCheckId


@dataclass(frozen=True, eq=False)
class FailingRows:
    """Rows that failed at least one row-level condition during a run.

    Each failing row is held once, however many conditions it failed.

    Attributes:
        rows: Every row that failed at least one condition, in read order,
            with the dataset's own schema.
        indices: For each key, the positions in ``rows`` of that key's
            failing rows, in read order. Runtimes key by plan key; runs pass
            the view check IDs, in suite order.
        invalid: For each check ID, the positions in ``rows`` of the rows
            that were invalid for it, in read order; runs fill it in for
            the checks whose expressions can fail. Runtimes leave it empty:
            to them, these are conditions like any other, in ``indices``.
        left_out: The dataset's columns that ``rows`` leaves out, each with
            why: a column Quollara cannot read exactly cannot be sent.
    """

    rows: pa.Table
    indices: Mapping[str, pa.Array[Any]]
    invalid: Mapping[str, pa.Array[Any]] = field(default_factory=dict)
    left_out: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def none(cls) -> FailingRows:
        """Returns an empty set of failing rows, for runs that captured none."""
        return cls(rows=pa.table({}), indices={})

    @property
    def check_ids(self) -> tuple[str, ...]:
        """The keys that captured rows, in order; check IDs for the view."""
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
            A row held only because it was invalid is left out.
        """
        reasons: list[list[str]] = [[] for _ in range(self.rows.num_rows)]
        for check_id, indices in self.indices.items():
            for index in indices.to_pylist():
                if index is not None:  # never null: every captured row is in rows
                    reasons[index].append(check_id)
        checks = pa.array(reasons, pa.list_(pa.string()))
        combined = self.rows.append_column(self.failed_checks_column, checks)
        if all(reasons):
            return combined
        failed = pa.array([i for i, r in enumerate(reasons) if r], pa.int64())
        return arrow.take(combined, failed)

    def invalid_for(self, check: str | HasCheckId) -> pa.Table:
        """Returns the rows that were invalid for one check, as they were read.

        Args:
            check: A check ID, or the rule object itself.

        Returns:
            The rows, in read order, with the dataset's own schema; an empty
            table if the check had none.

        Raises:
            KeyError: If the run looked for neither the check's failing rows
                nor its invalid rows, as :meth:`for_check` says.
        """
        check_id = check if isinstance(check, str) else check.check_id
        if check_id not in self.invalid:
            self.for_check(check_id)  # raises if the check was not looked for
            return self.rows.slice(0, 0)
        return arrow.take(self.rows, self.invalid[check_id])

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
            captured = ", ".join(repr(c) for c in self.indices) or "none"
            raise KeyError(
                f"no failing rows were captured for check {check_id!r}: it is "
                "not in the run, has no row-level condition, or errored; "
                f"checks with captured rows: {captured}"
            )
        return arrow.take(self.rows, self.indices[check_id])


class CapturedRows(Protocol):
    """The failing rows a runtime captured, transferable while it holds the read.

    A runtime that reads into memory has them already (:class:`InMemoryRows`);
    one that reads in place transfers them only when asked, into the view.

    Counts describe successfully captured rows, keyed by plan key, including
    zero counts. Selection errors belong to the compute result; transfer
    errors belong to the runtime and must not discard completed check outcomes.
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
            ExecutionError: If transfer fails or execution has been released.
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
