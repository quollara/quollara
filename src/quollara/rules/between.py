"""The Between rule: values lie within bounds."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.core.words import written
from quollara.rules._validity import check_mostly, mostly_suffix, share_outcome


@dataclass(frozen=True)
class Between(Rule):
    """A column's values lie within inclusive bounds.

    Either bound may be omitted for a one-sided check. Rows where the column
    is missing are skipped, and reported; use ``NotNull`` to require a
    value.

    Example::

        qa.rules.Between("quantity", 1, 100)
        qa.rules.Between("created_at", low=date(2020, 1, 1))

    Attributes:
        column: The column to check.
        low: The inclusive lower bound, or None for no lower bound.
        high: The inclusive upper bound, or None for no upper bound.
        mostly: The share of present values that must lie within the
            bounds, from 0 to 1.
    """

    rule_type: ClassVar[str] = "between"
    revision: ClassVar[int] = 1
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
        """Counts valid rows, present values, those out of bounds, and invalid rows.

        Also finds the smallest and largest values, which the failure
        message reports.
        """
        c = ir.col(self.column)
        return {
            "rows": ir.row_count(),
            "values": ir.count(c),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
            "minimum": ir.minimum(c),
            "maximum": ir.maximum(c),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose value is outside the bounds; missing values are skipped."""
        return ~self._within()

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the present values are within bounds."""
        outcome = share_outcome(
            values["values"],
            values["failing"],
            self.mostly,
            f"are {self._outside()}",
            skipped=values["rows"] - values["values"],
            missing_columns=(self.column,),
            invalid=values.get("invalid", 0),
        )
        if values["failing"]:
            lowest, highest = written(values["minimum"]), written(values["maximum"])
            found = f"values range from {lowest} to {highest}"
            outcome = dataclasses.replace(
                outcome, message=f"{outcome.message}; {found}"
            )
        return outcome

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        low, high = self.low, self.high
        if low is not None and high is not None:
            bounds = f"between {written(low)} and {written(high)}"
        elif low is not None:
            bounds = f"at least {written(low)}"
        else:
            bounds = f"at most {written(high)}"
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
            return f"outside [{written(low)}, {written(high)}]"
        if low is not None:
            return f"below {written(low)}"
        return f"above {written(high)}"
