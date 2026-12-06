"""The ColumnsAscending rule: values never go down from one column to a later one."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules import _pairs
from quollara.rules._validity import check_columns, check_mostly, mostly_suffix


@dataclass(frozen=True)
class ColumnsAscending(Rule):
    """In each row, values never go down from one column to a later one.

    For values that happen in order, such as an order's timestamps, or
    amounts that must not exceed the next, such as occupied ≤ capacity ≤
    funded. Every pair of present values is compared, not only neighbours,
    so a missing value between two others leaves their pair judged. A row
    with fewer than two values is skipped, and reported. Values are
    compared as they are stored, with no tolerance; the columns' types must
    compare with each other.

    Example:
        ```python
        qa.rules.ColumnsAscending(["created_at", "paid_at", "shipped_at"])
        qa.rules.ColumnsAscending(["start", "end"], strict=True)
        ```

    Attributes:
        columns: At least two columns, in the order their values ascend,
            stored as a tuple.
        strict: Whether each value must be greater than the one before; by
            default, equal values are in order.
        mostly: The share of rows with two values or more that must be in
            order, from 0 to 1.
    """

    rule_type: ClassVar[str] = "columns_ascending"
    revision: ClassVar[int] = 1
    columns: Sequence[str]
    strict: bool = False
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If ``columns`` is a single string.
            ValueError: If there are fewer than two columns, one is given
                twice, or ``mostly`` is not between 0 and 1.
        """
        object.__setattr__(
            self, "columns", check_columns("ColumnsAscending", self.columns)
        )
        check_mostly(self.mostly)

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, rows with two values, rows out of order, invalid rows.

        Also counts, for each column, the skipped rows where it is missing.
        """
        return _pairs.metrics(tuple(self.columns), self.failing_rows())

    def failing_rows(self) -> ir.Expr:
        """Rows where a present value is above, or not below, a later one."""
        if self.strict:
            return _pairs.failing(tuple(self.columns), lambda a, b: a.ge(b))
        return _pairs.failing(tuple(self.columns), lambda a, b: a.gt(b))

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the rows judged are in order."""
        return _pairs.outcome(
            tuple(self.columns), values, self.mostly, "are out of order"
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        columns = tuple(self.columns)
        sign = " < " if self.strict else " ≤ "
        suffix = mostly_suffix(self.mostly, of="rows")
        return (
            f"{sign.join(columns)}, {_pairs.which(columns)}{suffix}. "
            "Rows with fewer than two present values are skipped."
        )
