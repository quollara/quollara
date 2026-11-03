"""The NotInSet rule: values are none of the forbidden ones."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.core.words import written
from quollara.rules._validity import (
    check_mostly,
    listed,
    mostly_suffix,
    set_values,
    share_outcome,
)


@dataclass(frozen=True)
class NotInSet(Rule):
    """A column's values are none of the forbidden ones.

    For values that stand in for missing or unknown data, such as a
    placeholder phone number or a test account. Rows where the column is
    missing are skipped, and reported; use ``NotNull`` to require a value.

    Example::

        qa.rules.NotInSet("customer_email", ["none@example.org"])
        qa.rules.NotInSet("status", ["test", "void"], mostly=0.99)

    Attributes:
        column: The column to check.
        values: The forbidden values, stored as a tuple. At least one is
            required, and None is not allowed (use ``NotNull`` for missing
            values).
        mostly: The share of present values that must not be forbidden,
            from 0 to 1.
    """

    rule_type: ClassVar[str] = "not_in_set"
    revision: ClassVar[int] = 1
    column: str
    values: Sequence[ir.LiteralValue] = field(metadata={"unordered": True})
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If ``values`` is a single string, or holds an
                unsupported type.
            ValueError: If ``values`` is empty or holds None or NaN, or
                ``mostly`` is not between 0 and 1.
        """
        stored = set_values("NotInSet", self.values, "forbidden")
        object.__setattr__(self, "values", stored)
        check_mostly(self.mostly)
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, present values, forbidden ones, and invalid rows."""
        return {
            "rows": ir.row_count(),
            "values": ir.count(ir.col(self.column)),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose value is forbidden; missing values are skipped."""
        return ir.col(self.column).is_in(self.values)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the present values are not forbidden."""
        return share_outcome(
            values["values"],
            values["failing"],
            self.mostly,
            "are forbidden",
            skipped=values["rows"] - values["values"],
            missing_columns=(self.column,),
            invalid=values.get("invalid", 0),
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, listing up to five forbidden values."""
        values = tuple(self.values)
        if len(values) == 1:
            forbidden = f"is not {written(values[0])}"
        else:
            forbidden = f"is none of {listed(values)}"
        return f"{self.column} {forbidden}{mostly_suffix(self.mostly)}"
