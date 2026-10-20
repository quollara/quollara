"""The Matches rule: string values match a regular expression."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules._text import written
from quollara.rules._validity import check_mostly, mostly_suffix, share_outcome


@dataclass(frozen=True)
class Matches(Rule):
    r"""A string column's values match a regular expression; nulls are ignored.

    What counts as valid is yours to define, so Quollara ships no patterns.
    Prefer ``[0-9]`` to ``\d`` for digits: ``\d`` also matches non-ASCII
    digits, such as Arabic-Indic ones.

    Example::

        SKU = r"^[A-Z]{3}-[0-9]{4}$"
        qa.rules.Matches("sku", SKU, mostly=0.98)

    Attributes:
        column: The string column to check.
        pattern: A regular expression in the portable subset. It matches
            anywhere unless anchored with ``^`` and ``$``.
        mostly: The share of non-null values that must match, from 0 to 1.
    """

    rule_type: ClassVar[str] = "matches"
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
        """Counts the non-null values, and those that do not match."""
        values = ir.count(ir.col(self.column))
        return {"values": values, "invalid": ir.count_where(self.failing_rows())}

    def failing_rows(self) -> ir.Expr:
        """Rows whose value does not match; null values are not failures."""
        return ~ir.col(self.column).matches(self.pattern)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if the share of non-null values that match is at least ``mostly``."""
        return share_outcome(
            values["values"], values["invalid"], self.mostly, "do not match"
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        pattern = written(self.pattern)
        return f"{self.column} matches {pattern}{mostly_suffix(self.mostly)}"
