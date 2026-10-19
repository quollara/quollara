"""The Between rule: values lie within bounds."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules._validity import check_mostly, mostly_suffix, share_outcome


@dataclass(frozen=True)
class Between(Rule):
    """A column's values lie within inclusive bounds; nulls are ignored.

    Either bound may be omitted for a one-sided check.

    Example::

        qa.rules.Between("quantity", 1, 100)
        qa.rules.Between("created_at", low=date(2020, 1, 1))

    Attributes:
        column: The column to check.
        low: The inclusive lower bound, or None for no lower bound.
        high: The inclusive upper bound, or None for no upper bound.
        mostly: The share of non-null values that must lie within the
            bounds, from 0 to 1.
    """

    rule_type: ClassVar[str] = "between"
    column: str
    low: ir.LiteralValue | None = None
    high: ir.LiteralValue | None = None
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            ValueError: If neither bound is given, the bounds are reversed,
                a bound is NaN, or ``mostly`` is not between 0 and 1.
            TypeError: If a bound has an unsupported type.
        """
        check_mostly(self.mostly)
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts the non-null values and those outside the bounds.

        Also finds the smallest and largest values, which the failure
        message reports.
        """
        c = ir.col(self.column)
        return {
            "values": ir.count(c),
            "invalid": ir.count_where(self.failing_rows()),
            "minimum": ir.minimum(c),
            "maximum": ir.maximum(c),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose value is outside the bounds; null values are not failures."""
        return ~self._within()

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the non-null values are within bounds."""
        outcome = share_outcome(
            values["values"], values["invalid"], self.mostly, f"are {self._outside()}"
        )
        if values["invalid"]:
            lowest, highest = _shown(values["minimum"]), _shown(values["maximum"])
            found = f"values range from {lowest} to {highest}"
            outcome = dataclasses.replace(
                outcome, message=f"{outcome.message}; {found}"
            )
        return outcome

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        low, high = self.low, self.high
        if low is not None and high is not None:
            bounds = f"between {_shown(low)} and {_shown(high)}"
        elif low is not None:
            bounds = f"at least {_shown(low)}"
        else:
            bounds = f"at most {_shown(high)}"
        return f"{self.column} is {bounds}{mostly_suffix(self.mostly)}"

    def _within(self) -> ir.Expr:
        c, low, high = ir.col(self.column), self.low, self.high
        if low is not None and high is not None:
            return c.between(low, high)
        if low is not None:
            return c.ge(low)
        if high is not None:
            return c.le(high)
        raise ValueError("Between needs a low bound, a high bound, or both")

    def _outside(self) -> str:
        low, high = self.low, self.high
        if low is not None and high is not None:
            return f"outside [{_shown(low)}, {_shown(high)}]"
        if low is not None:
            return f"below {_shown(low)}"
        return f"above {_shown(high)}"


def _shown(value: object) -> str:
    """Shows strings quoted and other values as they print."""
    return repr(value) if isinstance(value, str) else str(value)
