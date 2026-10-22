"""The base class every failing-row destination shares."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping

import pyarrow as pa

from quollara.core.export import FailingRows
from quollara.core.result import HasCheckId, RunResult


class Destination(ABC):
    """A place to keep a run's failing rows, read back the same way everywhere.

    Destinations differ only in where rows are kept. Every destination is
    passed to ``qa.run(..., failing_rows=...)`` and read back with
    :meth:`all` and :meth:`for_check`. To keep rows somewhere new, subclass
    and implement :attr:`location`, :meth:`_store`, and :meth:`_load`.

    A destination holds the rows of the most recent run it was given;
    :attr:`run_id` says which run.
    """

    def __init__(self, *, limit: int | None = None) -> None:
        """Creates a destination that holds no run yet.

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

    @property
    @abstractmethod
    def location(self) -> str:
        """Where the most recent run's rows are kept.

        Recorded in ``RunResult.failing_rows``: for example ``"memory"``, a
        file's path, or a dataset partition's URI.
        """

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
        return self._load().check_ids if self._run_id is not None else ()

    def receive(self, result: RunResult, failing: FailingRows) -> Mapping[str, str]:
        """Keeps a run's failing rows, replacing any from an earlier run.

        ``qa.run()`` calls this; users do not need to. If the rows cannot be
        kept, the destination still holds the earlier run.

        Args:
            result: The provisional result, for provenance. Its finish time
                precedes this write; the runner finalizes timing and export
                outcome after this method returns. Persist stable provenance
                (run ID, start, snapshot), not a final run report.
            failing: The rows, with indices keyed by check ID in suite order.

        Returns:
            The columns not kept, because the destination cannot hold them,
            with why; empty if every column was kept.

        Raises:
            ExportError: If the rows cannot be kept.
        """
        left_out = self._store(result, failing)
        self._run_id = result.run_id
        return left_out

    def all(self) -> pa.Table:
        """Returns every failing row once, with the checks it failed.

        Returns:
            The dataset's columns, plus a ``failed_checks`` column listing
            the IDs of the checks each row failed, in suite order. If the
            dataset has a column of that name, the added one gets leading
            underscores until it differs.

        Raises:
            LookupError: If no run has used this destination yet, or its
                rows can no longer be read back, as when another run has
                replaced them or they are incomplete.
        """
        return self._held().combined()

    def for_check(self, check: str | HasCheckId) -> pa.Table:
        """Returns one check's failing rows, with the dataset's own schema.

        Args:
            check: A check ID, such as ``"not_null:order_id"`` or the
                ``name=`` given to the check, or the rule object itself.

        Returns:
            The check's failing rows, in read order.

        Raises:
            LookupError: If no run has used this destination yet, or its
                rows can no longer be read back, as when another run has
                replaced them or they are incomplete.
            KeyError: If the run did not look for the check's failing rows:
                it is not in the run, has no row-level condition, or
                errored. A check whose rows all passed gives an empty table.
        """
        return self._held().for_check(check)

    @abstractmethod
    def _store(self, result: RunResult, failing: FailingRows) -> Mapping[str, str]:
        """Keeps a run's failing rows, replacing any from an earlier run.

        Returns:
            The columns not kept, because the destination cannot hold them,
            with why; empty if every column was kept.

        Raises:
            ExportError: If the rows cannot be kept. The message describes
                the problem; the runner adds the location.
        """

    @abstractmethod
    def _load(self) -> FailingRows:
        """Returns the rows kept by the most recent :meth:`_store`."""

    def _held(self) -> FailingRows:
        if self._run_id is None:
            raise LookupError(
                "no failing rows yet: pass this destination to "
                "qa.run(..., failing_rows=...) first"
            )
        return self._load()
