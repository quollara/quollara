"""The Absent rule: a column has no value."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules._validity import check_mostly, mostly_suffix, share_outcome


@dataclass(frozen=True)
class Absent(Rule):
    """A column has no value: the opposite of ``NotNull``.

    Usually with ``where=``, for a value that must be missing in some rows,
    such as a cancellation reason on an order not cancelled. It judges
    missing values, so it skips no row.

    Example::

        not_cancelled = ir.col("status").ne("cancelled")
        qa.rules.Absent("cancel_reason", where=not_cancelled)

    Attributes:
        column: The column to check.
        mostly: The share of rows that must have no value, from 0 to 1.
        nan_is_missing: Whether floating-point NaNs also pass this check.
    """

    rule_type: ClassVar[str] = "absent"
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
        """Counts valid rows, those with a value, and invalid rows."""
        return {
            "rows": ir.row_count(),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows where the column has a value."""
        return ir.col(self.column).is_not_null(nan_is_missing=self.nan_is_missing)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the rows have no value."""
        return share_outcome(
            values["rows"],
            values["failing"],
            self.mostly,
            f"have {self.column}",
            unit="rows",
            invalid=values.get("invalid", 0),
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        statement = f"{self.column} is missing{mostly_suffix(self.mostly, of='rows')}"
        return (
            f"{statement}. NaN counts as missing." if self.nan_is_missing else statement
        )
