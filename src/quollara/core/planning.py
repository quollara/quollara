"""How a suite's checks become one plan, and how each check finds its results.

Every check's metrics, failing-row condition, and ``where=`` condition go
into one :class:`~quollara.core.runtime.Plan`, under keys made from the
check's position in the suite. Runs and ``qa.testing.evaluate`` build their
plans the same way, so both type-check and read numbers the same way.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

import pyarrow as pa

from quollara.core import ir
from quollara.core.capture import FailingRows
from quollara.core.missing import EMPTY, NAN, Missing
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

    @property
    def invalid(self) -> str:
        """The key of the metric that counts the rows a check's expressions fail on.

        It counts only the rows its ``where=`` selects.
        """
        return f"{self.index}:invalid"

    @property
    def invalid_where(self) -> str:
        """The key of the metric that counts the rows a check's ``where=`` fails on."""
        return f"{self.index}:invalid_where"

    def invalid_column(self, name: str) -> str:
        """The key that counts a column's invalid values among ``where=``'s rows."""
        return f"{self.index}:invalid_column:{name}"

    def invalid_where_column(self, name: str) -> str:
        """The key that counts a column's invalid values where ``where=`` fails."""
        return f"{self.index}:invalid_where_column:{name}"

    @property
    def invalid_rows(self) -> str:
        """The key of the condition that finds the rows :attr:`invalid` counts."""
        return f"{self.index}:invalid_rows"

    @property
    def invalid_where_rows(self) -> str:
        """The key of the condition that finds the rows :attr:`invalid_where` counts."""
        return f"{self.index}:invalid_where_rows"

    def deciding(self, check: Rule) -> tuple[str, ...]:
        """Returns the check's keys in the order that decides its one error.

        A check has one error: that of the first of these keys that has one.
        The rows its ``where=`` selects come first, then the rows its
        expressions fail on, then its metrics and its failing-row condition.

        Args:
            check: The check at this position.

        Returns:
            The keys, of which a plan may hold only some.
        """
        # The first two are scoped by where= alone, so a problem with where=
        # reads as one, and a problem with the check's own expressions reads
        # as its own, though its metrics are also scoped to the rows those
        # expressions do not fail on, which repeats them.
        metrics = (
            self.metric(name)
            for name, metric in check.metrics().items()
            if not isinstance(metric, ir.CountInvalid)
        )
        where = (self.applies_to,) if check.where is not None else ()
        return (*where, self.invalid_where, self.invalid, *metrics, self.failing_rows)


def invalid_values_key(column: str) -> str:
    """Returns the key of the metric that counts a column's invalid values.

    Args:
        column: A column whose values can be invalid.

    Returns:
        A key no check's key can be: they start with the check's position.
    """
    return f"values:{column}:invalid"


def row_expressions(check: Rule) -> tuple[ir.Expr, ...]:
    """Returns every row expression a check computes, but its ``where=``.

    Args:
        check: The check.

    Returns:
        The operands of its metrics, then its failing-row condition, if any.
    """
    found: list[ir.Expr] = []
    for metric in check.metrics().values():
        found.extend(_operands(metric))
    condition = check.failing_rows()
    if condition is not None:
        found.append(condition)
    return tuple(dict.fromkeys(found))


def _operands(node: ir.Node) -> list[ir.Expr]:
    found: list[ir.Expr] = []
    for name in node.__dataclass_fields__:
        value = getattr(node, name)
        for child in value if isinstance(value, tuple) else (value,):
            if isinstance(child, ir.Expr):
                found.append(child)
    return found


def plan_checks(
    checks: Sequence[Rule],
    *,
    failing_rows: bool,
    limit: int | None = None,
    failable: Collection[str] = (),
    where: ir.Expr | None = None,
) -> Plan:
    """Returns the plan that computes a suite's checks.

    A check with ``where=`` has its metrics and condition scoped to the rows
    the condition selects, and one more metric that counts those rows. A
    check whose expressions can fail on a row also leaves out the rows they
    fail on, and counts them, as it does the rows its ``where=`` fails on;
    with failing rows, it finds those rows too. A metric that is
    ``ir.count_invalid()`` is not planned: a run gives it these counts.

    A column whose values can be invalid fails where one is, so it is
    counted the same way, per column, for each check that reads it, and for
    the run. A row the suite's ``where=`` fails on is read, and invalid for
    every check.

    Args:
        checks: The suite's checks, in order.
        failing_rows: Whether to capture each check's failing rows.
        limit: The most failing rows to capture per check; None for all.
        failable: The columns whose values can be invalid.
        where: The suite's ``where=`` condition, or None.

    Returns:
        The plan, keyed by :class:`CheckKeys`.
    """
    metrics: dict[str, ir.Agg] = {
        invalid_values_key(name): ir.count_where(ir.fails(ir.col(name)))
        for name in failable
    }
    conditions: dict[str, ir.Expr] = {}
    scopes: dict[str, ir.Expr] = {}
    # A row the run's where= fails on is invalid for every check.
    run_where = (
        (where,) if where is not None and ir.can_fail(where, columns=failable) else ()
    )
    for index, check in enumerate(checks):
        keys = CheckKeys(index)
        owned = []
        for name, metric in check.metrics().items():
            if isinstance(metric, ir.CountInvalid):
                continue
            metrics[keys.metric(name)] = metric
            owned.append(keys.metric(name))
        condition = check.failing_rows() if failing_rows else None
        if condition is not None:
            conditions[keys.failing_rows] = condition
            owned.append(keys.failing_rows)
        where = check.where
        if where is not None:
            metrics[keys.applies_to] = ir.row_count()
            scopes[keys.applies_to] = where
            # A row its where= fails on is left out of every key it scopes,
            # and counted here.
            if ir.can_fail(where, columns=failable):
                metrics[keys.invalid_where] = ir.count_where(ir.fails(where))
                if failing_rows:
                    conditions[keys.invalid_where_rows] = ir.fails(where)
                read = set(ir.referenced_columns(*row_expressions(check), *run_where))
                for name in ir.referenced_columns(where):
                    if name in failable and name not in read:
                        either = ir.fails(ir.col(name)) & ir.fails(where)
                        metrics[keys.invalid_where_column(name)] = ir.count_where(
                            either
                        )
        expressions = (*row_expressions(check), *run_where)
        scope = where
        if ir.can_fail(*expressions, columns=failable):
            failure = ir.fails(*expressions)
            for name in ir.referenced_columns(*expressions):
                if name in failable:
                    column = keys.invalid_column(name)
                    metrics[column] = ir.count_where(ir.fails(ir.col(name)))
                    if where is not None:
                        scopes[column] = where
            metrics[keys.invalid] = ir.count_where(failure)
            if failing_rows:
                conditions[keys.invalid_rows] = failure
            if where is not None:
                scopes[keys.invalid] = where
                if failing_rows:
                    scopes[keys.invalid_rows] = where
            # The check's own keys read only its valid rows.
            valid = ~failure
            scope = valid if where is None else where & valid
        if scope is not None:
            scopes.update(dict.fromkeys(owned, scope))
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
    invalid: dict[str, pa.Array[Any]] = {}
    for index, check in enumerate(checks):
        keys = CheckKeys(index)
        found = [
            captured.indices[key]
            for key in (keys.invalid_rows, keys.invalid_where_rows)
            if key in captured.indices
        ]
        if found:
            # Both are positions in the same rows, in read order.
            positions = {i for array in found for i in array.to_pylist()}
            merged = sorted(i for i in positions if i is not None)
            invalid[check.check_id] = pa.array(merged, pa.int64())
    return FailingRows(
        rows=captured.rows,
        indices=indices,
        invalid=invalid,
        left_out=captured.left_out,
    )


def marked_plan(plan: Plan, missing: Missing) -> Plan:
    """Returns a plan whose column references carry a suite's markers.

    Every metric, condition and scope then sees what ``missing`` lists as
    missing, so the checks of a suite, and the quick test, agree about a row.
    """

    def marked[N: ir.Node](node: N) -> N:
        return ir.marked(node, lambda name: markers(missing, name))

    return Plan(
        metrics={key: marked(node) for key, node in plan.metrics.items()},
        failing_rows={key: marked(node) for key, node in plan.failing_rows.items()},
        failing_rows_limit=plan.failing_rows_limit,
        scopes={key: marked(node) for key, node in plan.scopes.items()},
    )


def markers(missing: Missing, name: str) -> ir.Markers:
    """A column's definition of missing, as the IR's column reference carries it."""
    found = missing.of_column(name)
    return ir.Markers(
        nan=NAN in found, empty=EMPTY in found, values=missing.values(name)
    )
