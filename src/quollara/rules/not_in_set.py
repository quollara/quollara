"""The NotInSet rule: values, or combinations, are none of the forbidden ones."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules import _sets
from quollara.rules._validity import check_mostly, mostly_suffix, skips_missing


@dataclass(frozen=True)
class NotInSet(Rule):
    """A column's values, or several columns' combinations, are not forbidden.

    For values that stand in for missing or unknown data, such as a
    placeholder phone number, a test account, or a location of ``(0, 0)``.
    Rows where a column is missing are skipped, and reported; use
    ``NotNull`` to require a value.

    Example:
        ```python
        qa.rules.NotInSet("customer_email", ["none@example.org"])
        qa.rules.NotInSet(["latitude", "longitude"], [(0, 0)])
        ```

    Attributes:
        column: The column to check; or several, stored as a tuple, whose
            combination in each row must not be forbidden.
        values: The forbidden values, stored as a tuple; for several
            columns, the forbidden combinations, each a tuple with one value
            per column. At least one is required, and None is not allowed
            (use ``NotNull`` for missing values).
        mostly: The share of present values, or of rows with every value,
            that must not be forbidden, from 0 to 1.
    """

    rule_type: ClassVar[str] = "not_in_set"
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
        column, values = _sets.stored("NotInSet", self.column, self.values, "forbidden")
        object.__setattr__(self, "column", column)
        object.__setattr__(self, "values", values)
        check_mostly(self.mostly)
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, those with every value, forbidden ones, and invalid rows.

        For several columns, also counts the rows where each column is
        missing, to say which were.
        """
        return _sets.metrics(self._column, self.failing_rows())

    def failing_rows(self) -> ir.Expr:
        """Rows whose value, or combination, is forbidden; missing ones are skipped."""
        return _sets.listed_in(self._column, tuple(self.values))

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the values, or combinations, are allowed."""
        problem = (
            "are forbidden"
            if isinstance(self.column, str)
            else "have a forbidden combination"
        )
        return _sets.decided(self._column, values, self.mostly, problem)

    def describe(self) -> str:
        """Returns the rule as a sentence, listing up to five forbidden values."""
        values = tuple(self.values)
        if len(values) == 1:
            forbidden = f"is not {_sets.written_value(self._column, values[0])}"
        else:
            forbidden = f"is none of {_sets.written_values(self._column, values)}"
        suffix = mostly_suffix(self.mostly, of=self._of)
        return (
            f"{_sets.subject(self._column)} {forbidden}{suffix}. "
            f"{skips_missing(self._column)}"
        )

    @property
    def _column(self) -> str | tuple[str, ...]:
        return self.column if isinstance(self.column, str) else tuple(self.column)

    @property
    def _of(self) -> str:
        return "present values" if isinstance(self.column, str) else "rows"
