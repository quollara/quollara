"""The InSet rule: values, or combinations of values, belong to an allowed set."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules import _sets
from quollara.rules._validity import check_mostly, mostly_suffix, skips_missing


@dataclass(frozen=True)
class InSet(Rule):
    """A column's values belong to an allowed set; or several columns' combinations.

    Rows where a column is missing are skipped, and reported; use
    ``NotNull`` to require a value.

    Example:
        ```python
        qa.rules.InSet("status", ["pending", "shipped", "delivered"])
        qa.rules.InSet(["country", "currency"], [("CA", "CAD"), ("US", "USD")])
        ```

    Attributes:
        column: The column to check; or several, stored as a tuple, whose
            combination in each row must be allowed.
        values: The allowed values, stored as a tuple; for several columns,
            the allowed combinations, each a tuple with one value per
            column. At least one is required, and None is not allowed (use
            ``NotNull`` for missing values).
        mostly: The share of present values, or of rows with every value,
            that must be allowed, from 0 to 1.
    """

    rule_type: ClassVar[str] = "in_set"
    revision: ClassVar[int] = 1
    column: str | Sequence[str]
    values: Sequence[Any] = field(metadata={"unordered": True})
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If ``values`` is a single string, holds an unsupported
                type, or, for several columns, holds a value that is not a
                combination.
            ValueError: If ``values`` is empty or holds None or NaN, a list
                of columns has fewer than two or one twice, a combination
                has another size, or ``mostly`` is not between 0 and 1.
        """
        column, values = _sets.stored("InSet", self.column, self.values, "allowed")
        object.__setattr__(self, "column", column)
        object.__setattr__(self, "values", values)
        check_mostly(self.mostly)
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, rows with every value, those not allowed, invalid rows.

        For several columns, also counts the rows where each column is
        missing, to say which were.
        """
        return _sets.metrics(self._column, self.failing_rows())

    def failing_rows(self) -> ir.Expr:
        """Rows whose value, or combination, is not allowed; missing are skipped."""
        outside = ~_sets.listed_in(self._column, tuple(self.values))
        return (
            outside
            if isinstance(self.column, str)
            else _sets.present(self._column) & outside
        )

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the values, or combinations, are allowed."""
        problem = (
            "are not in the set"
            if isinstance(self.column, str)
            else "have a combination that is not allowed"
        )
        return _sets.decided(self._column, values, self.mostly, problem)

    def describe(self) -> str:
        """Returns the rule as a sentence, listing up to five allowed values."""
        values = _sets.written_values(self._column, tuple(self.values))
        suffix = mostly_suffix(self.mostly, of=self._of)
        return (
            f"{_sets.subject(self._column)} is one of {values}{suffix}. "
            f"{skips_missing(self._column)}"
        )

    @property
    def _column(self) -> str | tuple[str, ...]:
        return self.column if isinstance(self.column, str) else tuple(self.column)

    @property
    def _of(self) -> str:
        return "present values" if isinstance(self.column, str) else "rows"
