"""The InSet rule: values belong to an allowed set."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules._validity import (
    check_mostly,
    listed,
    mostly_suffix,
    set_values,
    share_outcome,
)


@dataclass(frozen=True)
class InSet(Rule):
    """A column's values belong to an allowed set.

    Rows where the column is missing are skipped, and reported; use
    ``NotNull`` to require a value.

    Example::

        qa.rules.InSet("status", ["pending", "shipped", "delivered"])

    Attributes:
        column: The column to check.
        values: The allowed values, stored as a tuple. At least one is
            required, and None is not allowed (use ``NotNull`` for missing
            values).
        mostly: The share of present values that must be allowed, from 0
            to 1.
    """

    rule_type: ClassVar[str] = "in_set"
    revision: ClassVar[int] = 1
    column: str
    values: Sequence[ir.LiteralValue] = field(metadata={"unordered": True})
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If ``values`` is a single string, or holds an
                unsupported type.
            ValueError: If ``values`` is empty or holds None or NaN, or
                ``mostly`` is not between 0 and 1.
        """
        object.__setattr__(self, "values", set_values("InSet", self.values, "allowed"))
        check_mostly(self.mostly)
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, present values, those not in the set, and invalid rows."""
        return {
            "rows": ir.row_count(),
            "values": ir.count(ir.col(self.column)),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose value is not in the set; missing values are skipped."""
        return ~ir.col(self.column).is_in(self.values)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if the share of allowed present values is at least ``mostly``."""
        return share_outcome(
            values["values"],
            values["failing"],
            self.mostly,
            "are not in the set",
            skipped=values["rows"] - values["values"],
            missing_columns=(self.column,),
            invalid=values.get("invalid", 0),
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, listing up to five allowed values."""
        values = listed(tuple(self.values))
        return f"{self.column} is one of {values}{mostly_suffix(self.mostly)}"
