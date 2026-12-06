"""The Matches rule: string values match a regular expression."""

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
class Matches(Rule):
    r"""A string column's values match a regular expression.

    Rows where the column is missing are skipped, and reported; use
    ``NotNull`` to require a value.

    What counts as valid is yours to define, so Quollara ships no patterns.
    Write the characters you mean, such as ``[0-9]`` for ASCII digits.
    Classes such as ``\d``, and case-insensitive and verbose flags, are
    refused because engines interpret them differently; write explicit sets
    and cases, such as ``[Ww]omen``.

    Example:
        ```python
        SKU = r"^[A-Z]{3}-[0-9]{4}$"
        qa.rules.Matches("sku", SKU, mostly=0.98)
        ```

    Attributes:
        column: The string column to check.
        pattern: A regular expression in the portable subset. It matches
            anywhere unless anchored with ``^`` and ``$``.
        mostly: The share of present values that must match, from 0 to 1.
    """

    rule_type: ClassVar[str] = "matches"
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
        """Counts valid rows, present values, those not matching, and invalid rows."""
        return {
            "rows": ir.row_count(),
            "values": ir.count(ir.col(self.column)),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose value does not match; missing values are skipped."""
        return ~ir.col(self.column).matches(self.pattern)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if the share of present values that match is at least ``mostly``."""
        return share_outcome(
            values["values"],
            values["failing"],
            self.mostly,
            "do not match",
            skipped=values["rows"] - values["values"],
            missing_columns=(self.column,),
            invalid=values.get("invalid", 0),
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        pattern = written(self.pattern)
        return (
            f"{self.column} matches {pattern}{mostly_suffix(self.mostly)}. "
            f"{skips_missing(self.column)}"
        )
