"""Keeping a run's failing rows in memory, for notebooks and scripts."""

from __future__ import annotations

from collections.abc import Mapping

from quollara.core.export import FailingRows
from quollara.core.result import RunResult
from quollara.export.destination import Destination


class Memory(Destination):
    """Keeps a run's failing rows in memory.

    Example::

        failures = qa.export.Memory(limit=100)
        result = qa.run(suite, failing_rows=failures)
        failures.all()                                   # every failing row once
        failures.for_check("not_null:customer_email")    # one check's rows

    Every check with a row-level condition exports its failing rows,
    whatever its status, so a passing check exports the rows it tolerated.
    """

    def __init__(self, *, limit: int | None = None) -> None:
        """Creates an empty in-memory destination.

        Args:
            limit: The most failing rows to keep per check, in read order.
                None keeps every failing row.

        Raises:
            ValueError: If ``limit`` is negative.
        """
        super().__init__(limit=limit)
        self._failing = FailingRows.none()

    @property
    def location(self) -> str:
        """``"memory"``, recorded in ``RunResult.failing_rows``."""
        return "memory"

    def _store(self, result: RunResult, failing: FailingRows) -> Mapping[str, str]:
        self._failing = failing
        return {}

    def _load(self) -> FailingRows:
        return self._failing
