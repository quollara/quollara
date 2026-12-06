"""The NotMatches rule: string values do not match a regular expression."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.core.words import written
from quollara.rules._validity import (
    check_mostly,
    mostly_suffix,
    share_outcome,
    skips_missing,
)


@dataclass(frozen=True)
class NotMatches(Rule):
    """A string column's values do not match a regular expression.

    For text that must not appear, such as a test prefix or a placeholder.
    Patterns are those of ``Matches``. Rows where the column is missing are
    skipped, and reported; use ``NotNull`` to require a value.

    Example:
        ```python
        qa.rules.NotMatches("coupon", r"^TEST-")
        ```

    Attributes:
        column: The string column to check.
        pattern: A regular expression in the portable subset, as for
            ``Matches``. It matches anywhere unless anchored with ``^`` and
            ``$``.
        mostly: The share of present values that must not match, from 0
            to 1.
    """

    rule_type: ClassVar[str] = "not_matches"
    revision: ClassVar[int] = 1
    column: str
    pattern: str
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates ``mostly`` and the pattern when the rule is created.

        Raises:
            ValueError: If ``mostly`` is not between 0 and 1, or the pattern
                is invalid or not portable.
        """
        check_mostly(self.mostly)
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, present values, those matching, and invalid rows."""
        return {
            "rows": ir.row_count(),
            "values": ir.count(ir.col(self.column)),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose value matches; missing values are skipped."""
        return ir.col(self.column).matches(self.pattern)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the present values do not match."""
        return share_outcome(
            values["values"],
            values["failing"],
            self.mostly,
            f"match {written(self.pattern)}",
            skipped=values["rows"] - values["values"],
            missing_columns=(self.column,),
            invalid=values.get("invalid", 0),
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        pattern = written(self.pattern)
        return (
            f"{self.column} does not match {pattern}{mostly_suffix(self.mostly)}. "
            f"{skips_missing(self.column)}"
        )
