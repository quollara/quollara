"""The Between rule: values lie within bounds."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.core.words import agreeing, written
from quollara.rules._validity import (
    check_mostly,
    mostly_suffix,
    share_outcome,
    skips_missing,
)


@dataclass(frozen=True)
class Between(Rule):
    """A column's values lie within bounds.

    Either bound may be omitted for a one-sided check. Each bound is
    included unless ``include_low=False`` or ``include_high=False`` says
    otherwise, so ``Between("amount", low=0, include_low=False)`` requires
    amounts greater than 0. Values are compared as they are stored, with no
    tolerance. Rows where the column is missing are skipped, and reported;
    use ``NotNull`` to require a value.

    Example:
        ```python
        qa.rules.Between("quantity", 1, 100)
        qa.rules.Between("created_at", low=date(2020, 1, 1))
        year = date(2025, 1, 1), date(2026, 1, 1)
        qa.rules.Between("day", *year, include_high=False)
        ```

    Attributes:
        column: The column to check.
        low: The lower bound, or None for no lower bound.
        high: The upper bound, or None for no upper bound.
        mostly: The share of present values that must lie within the
            bounds, from 0 to 1.
        include_low: Whether a value equal to ``low`` is within the bounds.
        include_high: Whether a value equal to ``high`` is within the
            bounds.
    """

    rule_type: ClassVar[str] = "between"
    revision: ClassVar[int] = 1
    column: str
    low: ir.LiteralValue | None = None
    high: ir.LiteralValue | None = None
    mostly: float = 1.0
    include_low: bool = True
    include_high: bool = True

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            ValueError: If neither bound is given, the bounds are reversed,
                equal bounds leave one out, so that no value is within
                them, an end is left out without its bound, a bound is NaN,
                or ``mostly`` is not between 0 and 1.
            TypeError: If a bound has an unsupported type.
        """
        check_mostly(self.mostly)
        for end in ("low", "high"):
            if not getattr(self, f"include_{end}") and getattr(self, end) is None:
                raise ValueError(f"include_{end}=False needs a {end} bound")
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, present values, those out of bounds, and invalid rows.

        Also finds the smallest and largest values, which the failure
        message reports.
        """
        c = ir.col(self.column)
        # The numbers alone give the range, and a NaN counted as a value is
        # said in words; where a NaN is missing, there is none.
        numbers = ir.Col(self.column, missing=ir.Markers(nan=True))
        nan = ir.IsNull(c, nan_is_missing=True) & ~c.is_null()
        return {
            "rows": ir.row_count(),
            "values": ir.count(c),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
            "minimum": ir.minimum(numbers),
            "maximum": ir.maximum(numbers),
            "not_a_number": ir.count_where(self.failing_rows() & nan),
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
            outcome = dataclasses.replace(
                outcome, message=f"{outcome.message}{_found(values)}"
            )
        return outcome

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        low, high = self.low, self.high
        closed = self.include_low and self.include_high
        if low is not None and high is not None and closed:
            bounds = f"between {written(low)} and {written(high)}"
        else:
            ends = []
            if low is not None:
                at = "at least" if self.include_low else "greater than"
                ends.append(f"{at} {written(low)}")
            if high is not None:
                at = "at most" if self.include_high else "less than"
                ends.append(f"{at} {written(high)}")
            bounds = " and ".join(ends)
        return (
            f"{self.column} is {bounds}{mostly_suffix(self.mostly)}. "
            f"{skips_missing(self.column)}"
        )

    def _within(self) -> ir.Expr:
        c, low, high = ir.col(self.column), self.low, self.high
        if low is not None and high is not None:
            # Built first, so reversed bounds are refused whatever the ends.
            both = c.between(low, high)
            if self.include_low and self.include_high:
                return both
            if ir.written_order(low, high) == 0:
                raise ValueError(
                    f"no value is within {written(low)} and {written(high)} with "
                    "an end left out; include both ends to require that value"
                )
        parts = []
        if low is not None:
            parts.append(c.ge(low) if self.include_low else c.gt(low))
        if high is not None:
            parts.append(c.le(high) if self.include_high else c.lt(high))
        if not parts:
            raise ValueError("Between needs a low bound, a high bound, or both")
        return parts[0] if len(parts) == 1 else parts[0] & parts[1]

    def _outside(self) -> str:
        low, high = self.low, self.high
        if low is not None and high is not None:
            opening = "[" if self.include_low else "("
            closing = "]" if self.include_high else ")"
            return f"outside {opening}{written(low)}, {written(high)}{closing}"
        if low is not None:
            at = "below" if self.include_low else "not greater than"
            return f"{at} {written(low)}"
        at = "above" if self.include_high else "not less than"
        return f"{at} {written(high)}"


def _found(values: Mapping[str, Any]) -> str:
    """What the failing values were: those not a number, and the range of the rest.

    Such as ``"; values range from 2 to 250"``, or, where a NaN counts as a
    value, ``": it is not a number; the numbers range from 87.4 to 101.25"``.
    """
    failing, nan = values["failing"], values.get("not_a_number", 0)
    said = ""
    if nan:
        if nan == failing:
            said = ": it is not a number" if nan == 1 else ": they are not numbers"
        else:
            said = f": {nan} of them {agreeing(nan, 'are')} not a number"
    if values["minimum"] is None:
        return said
    lowest, highest = written(values["minimum"]), written(values["maximum"])
    which = "the numbers" if nan else "values"
    return f"{said}; {which} range from {lowest} to {highest}"
