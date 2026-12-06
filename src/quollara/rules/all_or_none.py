"""The AllOrNone rule: columns are all present or all missing, in each row."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules._validity import (
    check_columns,
    check_mostly,
    joined,
    mostly_suffix,
    share_outcome,
)


@dataclass(frozen=True)
class AllOrNone(Rule):
    """In each row, the columns are all present or all missing.

    For values that only make sense together, such as a promotion's start
    and end, or an address's parts. It judges missing values, so it skips
    no row. To require the values, use ``NotNull``; to require them absent,
    ``Absent``.

    Example:
        ```python
        qa.rules.AllOrNone(["promo_start", "promo_end"])
        ```

    Attributes:
        columns: At least two columns, stored as a tuple.
        mostly: The share of rows that must have all or none, from 0 to 1.
    """

    rule_type: ClassVar[str] = "all_or_none"
    revision: ClassVar[int] = 1
    columns: Sequence[str]
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If ``columns`` is a single string.
            ValueError: If there are fewer than two columns, one is given
                twice, or ``mostly`` is not between 0 and 1.
        """
        object.__setattr__(self, "columns", check_columns("AllOrNone", self.columns))
        check_mostly(self.mostly)

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, those with some values but not all, and invalid rows."""
        return {
            "rows": ir.row_count(),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows with some of the columns present, but not all."""
        columns = tuple(self.columns)
        present = ir.count_true(*(ir.col(name).is_not_null() for name in columns))
        return present.between(1, len(columns) - 1)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the rows have all or none."""
        return share_outcome(
            values["rows"],
            values["failing"],
            self.mostly,
            "have some of the columns, not all",
            unit="rows",
            invalid=values.get("invalid", 0),
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        suffix = mostly_suffix(self.mostly, of="rows")
        return f"{joined(tuple(self.columns))} are all present or all missing{suffix}"
