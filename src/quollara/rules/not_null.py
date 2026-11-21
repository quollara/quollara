"""The NotNull rule: a column has no missing values."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule, Unit
from quollara.core.words import agreeing
from quollara.rules._validity import check_mostly


@dataclass(frozen=True)
class NotNull(Rule):
    """A column has no missing values, or at most a tolerated share of them.

    It is the rule that requires a value: other rules skip the rows where
    their column is missing.

    Example::

        qa.rules.NotNull("order_id")
        qa.rules.NotNull("customer_email", mostly=0.95)

    Attributes:
        column: The column to check.
        mostly: The share of rows that must have a value, from 0 to 1. The
            default of 1 requires every row to have one.
        nan_is_missing: Whether floating-point NaNs also fail this check.
    """

    rule_type: ClassVar[str] = "not_null"
    revision: ClassVar[int] = 1
    column: str
    mostly: float = 1.0
    nan_is_missing: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        """Validates the threshold and missing-value policy.

        Raises:
            ValueError: If ``mostly`` is not between 0 and 1.
            TypeError: If ``nan_is_missing`` is not a boolean.
        """
        check_mostly(self.mostly)
        if not isinstance(self.nan_is_missing, bool):
            raise TypeError("nan_is_missing must be a bool")

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts the valid rows, those missing the column, and the invalid rows."""
        missing = ir.count_where(self.failing_rows())
        return {
            "rows": ir.row_count(),
            "missing": missing,
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows where the column is missing."""
        return ir.col(self.column).is_null(nan_is_missing=self.nan_is_missing)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if the share of rows with a value is at least ``mostly``.

        With no rows, it passes, because there is nothing to check. No row is
        skipped: a missing value is what this rule checks. An invalid row
        has no value it can use, so it counts against the share.

        Args:
            values: The computed ``rows`` (the valid ones), ``missing`` and
                ``invalid`` counts.

        Returns:
            The outcome: the share of rows with a valid value, required to
            be at least ``mostly``, with the number of missing values as the
            failing count.
        """
        rows, missing = values["rows"], values["missing"]
        invalid = values.get("invalid", 0)
        if rows + invalid == 0:
            return Outcome.vacuous_pass("no rows to check", skipped=0)
        share = (rows - missing) / (rows + invalid)
        return Outcome.within(
            share,
            minimum=self.mostly,
            unit=Unit.SHARE,
            failing=missing,
            skipped=0,
            message=f"{missing} of {rows} rows {agreeing(missing, 'are')} missing "
            f"{self.column}",
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        if self.mostly == 1:
            statement = f"{self.column} has no missing values"
        else:
            statement = (
                f"{self.column} is present in at least {self.mostly * 100:g}% of rows"
            )
        return (
            f"{statement}. NaN counts as missing." if self.nan_is_missing else statement
        )
