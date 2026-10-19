"""The RowCount rule: the dataset has a number of rows within bounds."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule


@dataclass(frozen=True)
class RowCount(Rule):
    """The dataset has a number of rows within inclusive bounds.

    This is a dataset-level rule, so it has no failing rows to export.

    Example::

        qa.rules.RowCount(min=1)
        qa.rules.RowCount(min=100, max=200_000)

    Attributes:
        min: The fewest rows allowed, or None for no minimum.
        max: The most rows allowed, or None for no maximum.
    """

    rule_type: ClassVar[str] = "row_count"
    min: int | None = None
    max: int | None = None

    def __post_init__(self) -> None:
        """Validates the bounds when the rule is created.

        Raises:
            ValueError: If neither bound is given, a bound is negative, or
                ``min`` is greater than ``max``.
            TypeError: If a bound is not an integer.
        """
        if self.min is None and self.max is None:
            raise ValueError("RowCount needs a min, a max, or both")
        for label, bound in (("min", self.min), ("max", self.max)):
            if bound is None:
                continue
            if isinstance(bound, bool) or not isinstance(bound, int):
                raise TypeError(f"RowCount {label} must be an integer, got {bound!r}")
            if bound < 0:
                raise ValueError(f"RowCount {label} must not be negative, got {bound}")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"RowCount min {self.min} is greater than max {self.max}")

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts every row."""
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if the row count is within the bounds."""
        rows: int = values["rows"]
        within = (self.min is None or rows >= self.min) and (
            self.max is None or rows <= self.max
        )
        return Outcome.passed_if(
            within,
            observed=rows,
            expected=self._bounds(),
            message=f"the dataset has {rows:,} {_rows(rows)}",
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        last = self.max if self.max is not None else self.min
        return f"the dataset has {self._bounds()} {_rows(last)}"

    def _bounds(self) -> str:
        if self.min is not None and self.max is not None:
            return f"between {self.min:,} and {self.max:,}"
        if self.min is not None:
            return f"at least {self.min:,}"
        return f"at most {self.max:,}"


def _rows(count: int | None) -> str:
    return "row" if count == 1 else "rows"
