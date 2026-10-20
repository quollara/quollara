"""The NotNull rule: a column has no missing values."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule, Unit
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
    """

    rule_type: ClassVar[str] = "not_null"
    column: str
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates ``mostly``.

        Raises:
            ValueError: If ``mostly`` is not between 0 and 1.
        """
        check_mostly(self.mostly)

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts all rows, and the rows where the column is missing."""
        missing = ir.count_where(ir.col(self.column).is_null())
        return {"rows": ir.row_count(), "missing": missing}

    def failing_rows(self) -> ir.Expr:
        """Rows where the column is missing."""
        return ir.col(self.column).is_null()

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if the share of rows with a value is at least ``mostly``.

        A dataset with no rows passes, because there is nothing to check. No
        row is skipped: a missing value is what this rule checks.

        Args:
            values: The computed ``rows`` and ``missing`` counts.

        Returns:
            The outcome: the share of rows with a value, required to be at
            least ``mostly``, with the number of missing values as the
            failing count.
        """
        rows, missing = values["rows"], values["missing"]
        if rows == 0:
            return Outcome.vacuous_pass("the dataset has no rows", skipped=0)
        share = (rows - missing) / rows
        return Outcome.within(
            share,
            minimum=self.mostly,
            unit=Unit.SHARE,
            failing_count=missing,
            skipped=0,
            message=f"{missing} of {rows} rows are missing {self.column}",
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        if self.mostly == 1:
            return f"{self.column} has no missing values"
        return f"{self.column} is present in at least {self.mostly * 100:g}% of rows"
