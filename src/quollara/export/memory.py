"""Keeping a run's failing rows in memory, for notebooks and scripts."""

from __future__ import annotations

import pyarrow as pa

from quollara.core import arrow
from quollara.core.export import FailingRows
from quollara.core.result import HasCheckId


class Memory:
    """Keeps a run's failing rows in memory.

    Example::

        failures = qa.export.Memory(limit=100)
        result = qa.run(suite, failing_rows=failures)
        failures.all()                                   # every failing row once
        failures.for_check("not_null:Business Phone")    # one check's rows

    Every check with a row-level condition exports its failing rows,
    whatever its status, so a passing check exports the rows it tolerated.
    The destination holds the rows of the most recent run it was given;
    ``run_id`` says which run.
    """

    def __init__(self, *, limit: int | None = None) -> None:
        """Creates an empty in-memory destination.

        Args:
            limit: The most failing rows to keep per check, in read order.
                None keeps every failing row.

        Raises:
            ValueError: If ``limit`` is negative.
        """
        if limit is not None and limit < 0:
            raise ValueError("limit must not be negative")
        self._limit = limit
        self._run_id: str | None = None
        self._failing: FailingRows | None = None

    @property
    def name(self) -> str:
        """Destination name, recorded as ``RunResult.exported_to``."""
        return "memory"

    @property
    def limit(self) -> int | None:
        """The most failing rows kept per check; None keeps all."""
        return self._limit

    @property
    def run_id(self) -> str | None:
        """The run whose rows are held, or None before any run."""
        return self._run_id

    @property
    def check_ids(self) -> tuple[str, ...]:
        """The checks that exported rows, in suite order."""
        return tuple(self._failing.indices) if self._failing is not None else ()

    def receive(self, run_id: str, failing: FailingRows) -> None:
        """Holds a run's failing rows, replacing any from an earlier run.

        ``qa.run()`` calls this; users do not need to.

        Args:
            run_id: The run that captured the rows.
            failing: The rows, with indices keyed by check ID in suite order.
        """
        self._run_id = run_id
        self._failing = failing

    def all(self) -> pa.Table:
        """Returns every failing row once, with the checks it failed.

        Returns:
            The dataset's columns, plus a ``failed_checks`` column listing
            the IDs of the checks each row failed, in suite order. If the
            dataset already has a ``failed_checks`` column, leading
            underscores are added to the new column's name until it is
            unique.

        Raises:
            LookupError: If no run has used this destination yet.
        """
        failing = self._held()
        reasons: list[list[str]] = [[] for _ in range(failing.rows.num_rows)]
        for check_id, indices in failing.indices.items():
            for index in indices.to_pylist():
                if index is not None:  # never null: every exported row is in rows
                    reasons[index].append(check_id)
        column = "failed_checks"
        while column in failing.rows.column_names:
            column = f"_{column}"
        return failing.rows.append_column(
            column, pa.array(reasons, pa.list_(pa.string()))
        )

    def for_check(self, check: str | HasCheckId) -> pa.Table:
        """Returns one check's failing rows, with the dataset's own schema.

        Args:
            check: A check ID, such as ``"not_null:Licence No."`` or the
                ``name=`` given to the check, or the rule object itself.

        Returns:
            The check's failing rows, in read order.

        Raises:
            LookupError: If no run has used this destination yet.
            KeyError: If the check exported no rows: it is not in the run,
                has no row-level condition, or errored.
        """
        failing = self._held()
        check_id = check if isinstance(check, str) else check.check_id
        if check_id not in failing.indices:
            exported = ", ".join(repr(c) for c in failing.indices) or "none"
            raise KeyError(
                f"no failing rows were exported for check {check_id!r}: it is "
                "not in the run, has no row-level condition, or errored; "
                f"checks with exported rows: {exported}"
            )
        return arrow.take(failing.rows, failing.indices[check_id])

    def _held(self) -> FailingRows:
        if self._failing is None:
            raise LookupError(
                "no failing rows yet: pass this destination to "
                "qa.run(..., failing_rows=...) first"
            )
        return self._failing
