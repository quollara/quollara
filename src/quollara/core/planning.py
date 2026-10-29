"""How a suite's checks become one plan, and how each check finds its results.

Every check's metrics, failing-row condition, and ``where=`` condition go
into one :class:`~quollara.core.runtime.Plan`, under keys made from the
check's position in the suite. Runs and ``qa.testing.evaluate`` build their
plans the same way, so both type-check and read numbers the same way.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from quollara.core import ir
from quollara.core.capture import FailingRows
from quollara.core.rule import Rule
from quollara.core.runtime import Plan


@dataclass(frozen=True, slots=True)
class CheckKeys:
    """A check's keys in a plan, made from its position in the suite.

    Attributes:
        index: The check's position in the suite.
    """

    index: int

    def metric(self, name: str) -> str:
        """Returns the key of one of the check's metrics."""
        # The position holds no ".", so keys of different checks never
        # collide, whatever their metric names are.
        return f"{self.index}.{name}"

    @property
    def failing_rows(self) -> str:
        """The key of the check's failing-row condition."""
        # Metric keys always hold a ".", so a bare position cannot collide.
        return str(self.index)

    @property
    def applies_to(self) -> str:
        """The key of the metric that counts the rows ``where=`` selects."""
        # No "." as in metric keys, and not only digits as in condition keys.
        return f"{self.index}:applies_to"


def plan_checks(
    checks: Sequence[Rule], *, failing_rows: bool, limit: int | None = None
) -> Plan:
    """Returns the plan that computes a suite's checks.

    A check with ``where=`` has its metrics and condition scoped to the rows
    the condition selects, and one more metric that counts those rows.

    Args:
        checks: The suite's checks, in order.
        failing_rows: Whether to capture each check's failing rows.
        limit: The most failing rows to capture per check; None for all.

    Returns:
        The plan, keyed by :class:`CheckKeys`.
    """
    metrics: dict[str, ir.Agg] = {}
    conditions: dict[str, ir.Expr] = {}
    scopes: dict[str, ir.Expr] = {}
    for index, check in enumerate(checks):
        keys = CheckKeys(index)
        owned = []
        for name, metric in check.metrics().items():
            metrics[keys.metric(name)] = metric
            owned.append(keys.metric(name))
        condition = check.failing_rows() if failing_rows else None
        if condition is not None:
            conditions[keys.failing_rows] = condition
            owned.append(keys.failing_rows)
        if check.where is not None:
            metrics[keys.applies_to] = ir.row_count()
            owned.append(keys.applies_to)
            scopes.update(dict.fromkeys(owned, check.where))
    return Plan(
        metrics=metrics,
        failing_rows=conditions,
        failing_rows_limit=limit if failing_rows else None,
        scopes=scopes,
    )


def by_check_id(checks: Sequence[Rule], captured: FailingRows | None) -> FailingRows:
    """Returns captured failing rows keyed by check ID instead of plan key.

    Args:
        checks: The suite's checks, in order.
        captured: The failing rows a runtime captured, keyed by plan key, or
            None if it captured none.

    Returns:
        The same rows, with indices keyed by check ID, in suite order.
    """
    if captured is None:
        return FailingRows.none()
    indices = {
        check.check_id: captured.indices[CheckKeys(index).failing_rows]
        for index, check in enumerate(checks)
        if CheckKeys(index).failing_rows in captured.indices
    }
    return FailingRows(rows=captured.rows, indices=indices)
