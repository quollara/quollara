"""The InSet rule: values belong to an allowed set."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules._text import written
from quollara.rules._validity import check_mostly, mostly_suffix, share_outcome

_LISTED = 5


@dataclass(frozen=True)
class InSet(Rule):
    """A column's values belong to an allowed set; nulls are ignored.

    Example::

        qa.rules.InSet("status", ["pending", "shipped", "delivered"])

    Attributes:
        column: The column to check.
        values: The allowed values, stored as a tuple. At least one is
            required, and None is not allowed (use ``NotNull`` for nulls).
        mostly: The share of non-null values that must be allowed, from 0
            to 1.
    """

    rule_type: ClassVar[str] = "in_set"
    column: str
    values: Sequence[ir.LiteralValue]
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If ``values`` is a single string, or holds an
                unsupported type.
            ValueError: If ``values`` is empty or holds None or NaN, or
                ``mostly`` is not between 0 and 1.
        """
        if isinstance(self.values, str | bytes):
            raise TypeError("InSet expects a collection of values, not a string")
        values = tuple(self.values)
        if not values:
            raise ValueError("InSet needs at least one allowed value")
        object.__setattr__(self, "values", values)
        check_mostly(self.mostly)
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts the non-null values, and those not in the set."""
        values = ir.count(ir.col(self.column))
        return {"values": values, "invalid": ir.count_where(self.failing_rows())}

    def failing_rows(self) -> ir.Expr:
        """Rows whose value is not in the set; null values are not failures."""
        return ~ir.col(self.column).is_in(self.values)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if the share of allowed non-null values is at least ``mostly``."""
        return share_outcome(
            values["values"], values["invalid"], self.mostly, "are not in the set"
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, listing up to five allowed values."""
        listed = ", ".join(written(value) for value in self.values[:_LISTED])
        if len(self.values) > _LISTED:
            listed += f" and {len(self.values) - _LISTED} more"
        return f"{self.column} is one of {listed}{mostly_suffix(self.mostly)}"
