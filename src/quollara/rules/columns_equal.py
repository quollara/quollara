"""The ColumnsEqual rule: columns hold the same value in each row."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules import _pairs
from quollara.rules._validity import check_columns, check_mostly, mostly_suffix


@dataclass(frozen=True)
class ColumnsEqual(Rule):
    """In each row, the columns hold the same value.

    For values that must agree, such as a billing and a shipping country.
    Every pair of present values is compared, so a row with fewer than two
    values is skipped, and reported. Values are compared as they are
    stored, with no tolerance; the columns' types must compare with each
    other. To check that a column is the sum of others, use ``SumEquals``.

    Example:
        ```python
        qa.rules.ColumnsEqual(["billing_country", "shipping_country"])
        ```

    Attributes:
        columns: At least two columns, stored as a tuple.
        mostly: The share of rows with two values or more that must agree,
            from 0 to 1.
    """

    rule_type: ClassVar[str] = "columns_equal"
    revision: ClassVar[int] = 1
    columns: Sequence[str]
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If ``columns`` is a single string.
            ValueError: If there are fewer than two columns, one is given
                twice, or ``mostly`` is not between 0 and 1.
        """
        object.__setattr__(self, "columns", check_columns("ColumnsEqual", self.columns))
        check_mostly(self.mostly)

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, rows with two values, rows that differ, invalid rows.

        Also counts, for each column, the skipped rows where it is missing.
        """
        return _pairs.metrics(tuple(self.columns), self.failing_rows())

    def failing_rows(self) -> ir.Expr:
        """Rows where two present values differ."""
        return _pairs.failing(tuple(self.columns), lambda a, b: a.ne(b))

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the rows judged agree."""
        return _pairs.outcome(
            tuple(self.columns), values, self.mostly, "have different values"
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        columns = tuple(self.columns)
        suffix = mostly_suffix(self.mostly, of="rows")
        return (
            f"{' = '.join(columns)}, {_pairs.which(columns)}{suffix}. "
            "Rows with fewer than two present values are skipped."
        )
