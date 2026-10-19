"""The contract between runs and failing-row export destinations.

Results and reports never contain data values. Rows that fail a check's
row-level condition are captured during the run's own read and handed to a
destination the user chose, such as ``qa.export.Memory``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import pyarrow as pa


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


class FailingRowDestination(Protocol):
    """Where a run sends the rows that failed its checks."""

    @property
    def name(self) -> str:
        """Destination name, recorded as ``RunResult.exported_to``."""
        ...

    @property
    def limit(self) -> int | None:
        """The most rows to keep per check, in read order; None keeps all."""
        ...

    def receive(self, run_id: str, failing: FailingRows) -> None:
        """Takes a run's failing rows, keyed by check ID.

        Args:
            run_id: The run that captured the rows.
            failing: The rows, with indices keyed by check ID in suite order.
        """
        ...
