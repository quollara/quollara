"""The LengthBetween rule: text has a number of characters within bounds."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules._validity import (
    check_mostly,
    mostly_suffix,
    share_outcome,
    skips_missing,
)


@dataclass(frozen=True)
class LengthBetween(Rule):
    """A string column's values have a number of characters within bounds.

    Both bounds are inclusive, and either may be omitted; equal bounds
    require that exact length. Characters are counted as ``str_len`` counts
    them, the same on every runtime. Rows where the column is missing are
    skipped, and reported; use ``NotNull`` to require a value.

    Example:
        ```python
        qa.rules.LengthBetween("sku", 8, 8)
        qa.rules.LengthBetween("name", low=1, high=40)
        ```

    Attributes:
        column: The string column to check.
        low: The fewest characters a value may have, or None.
        high: The most characters a value may have, or None.
        mostly: The share of present values that must have such a length,
            from 0 to 1.
    """

    rule_type: ClassVar[str] = "length_between"
    revision: ClassVar[int] = 1
    column: str
    low: int | None = None
    high: int | None = None
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If a bound is not a whole number.
            ValueError: If neither bound is given, a bound is negative, the
                bounds are reversed, or ``mostly`` is not between 0 and 1.
        """
        if self.low is None and self.high is None:
            raise ValueError("LengthBetween needs a low bound, a high bound, or both")
        for name in ("low", "high"):
            bound = getattr(self, name)
            if bound is None:
                continue
            if isinstance(bound, bool) or not isinstance(bound, int):
                raise TypeError(f"{name} must be a whole number, got {bound!r}")
            if bound < 0:
                raise ValueError(f"{name} must not be negative, got {bound}")
        if self.low is not None and self.high is not None and self.low > self.high:
            raise ValueError(
                f"LengthBetween bounds are reversed: {self.low} is greater than "
                f"{self.high}"
            )
        check_mostly(self.mostly)

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, present values, those of another length, and invalid rows.

        Also finds the shortest and longest lengths, which the failure
        message reports.
        """
        length = ir.col(self.column).str_len()
        return {
            "rows": ir.row_count(),
            "values": ir.count(ir.col(self.column)),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
            "shortest": ir.minimum(length),
            "longest": ir.maximum(length),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose value has another length; missing values are skipped."""
        length = ir.col(self.column).str_len()
        if self.low is not None and self.high is not None:
            return ~length.between(self.low, self.high)
        if self.low is not None:
            return length.lt(self.low)
        assert self.high is not None  # __post_init__ requires a bound
        return length.gt(self.high)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the present values have such a length."""
        outcome = share_outcome(
            values["values"],
            values["failing"],
            self.mostly,
            self._other(),
            skipped=values["rows"] - values["values"],
            missing_columns=(self.column,),
            invalid=values.get("invalid", 0),
        )
        if values["failing"]:
            shortest, longest = values["shortest"], values["longest"]
            found = f"lengths range from {shortest} to {longest}"
            outcome = dataclasses.replace(
                outcome, message=f"{outcome.message}; {found}"
            )
        return outcome

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        low, high = self.low, self.high
        if low is not None and high is not None:
            length = (
                f"exactly {_characters(low)}"
                if low == high
                else f"{low} to {_characters(high)}"
            )
        elif low is not None:
            length = f"at least {_characters(low)}"
        else:
            assert high is not None  # __post_init__ requires a bound
            length = f"at most {_characters(high)}"
        return (
            f"{self.column} has {length}{mostly_suffix(self.mostly)}. "
            f"{skips_missing(self.column)}"
        )

    def _other(self) -> str:
        low, high = self.low, self.high
        if low is not None and high is not None:
            if low == high:
                return f"do not have {_characters(low)}"
            return f"do not have {low} to {_characters(high)}"
        if low is not None:
            return f"have fewer than {_characters(low)}"
        assert high is not None  # __post_init__ requires a bound
        return f"have more than {_characters(high)}"


def _characters(count: int) -> str:
    return f"{count} character" if count == 1 else f"{count} characters"
