"""The NotNull rule: a column has no null values."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule


@dataclass(frozen=True)
class NotNull(Rule):
    """A column has no null values, or at most a tolerated share of them.

    Example::

        qa.rules.NotNull("Licence No.")
        qa.rules.NotNull("Ward", mostly=0.95)

    Attributes:
        column: The column to check.
        mostly: The share of rows that must be non-null, from 0 to 1. The
            default of 1 requires every row to be non-null.
    """

    rule_type: ClassVar[str] = "not_null"
    column: str
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates ``mostly``.

        Raises:
            ValueError: If ``mostly`` is not between 0 and 1.
        """
        if not 0 <= self.mostly <= 1:
            raise ValueError(f"mostly must be between 0 and 1, got {self.mostly}")

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts all rows, and the rows where the column is null."""
        nulls = ir.count_where(ir.col(self.column).is_null())
        return {"rows": ir.row_count(), "nulls": nulls}

    def failing_rows(self) -> ir.Expr:
        """Rows where the column is null."""
        return ir.col(self.column).is_null()

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if the share of non-null rows is at least ``mostly``.

        A dataset with no rows passes, because there is nothing to check.

        Args:
            values: The computed ``rows`` and ``nulls`` counts.

        Returns:
            The outcome, with the non-null share as the observed value and
            the number of null rows as the failing count.
        """
        rows, nulls = values["rows"], values["nulls"]
        if rows == 0:
            return Outcome.vacuous_pass("the dataset has no rows")
        share = (rows - nulls) / rows
        return Outcome.passed_if(
            share >= self.mostly,
            observed=share,
            expected=self.mostly,
            failing_count=nulls,
            message=f"{nulls:,} of {rows:,} rows are null",
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        if self.mostly == 1:
            return f"{self.column} has no null values"
        return f"{self.column} is non-null in at least {self.mostly * 100:g}% of rows"
