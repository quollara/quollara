"""The SumEquals rule: columns add up to a column, or a number, in each row."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.core.words import written
from quollara.rules._validity import (
    check_columns,
    check_mostly,
    missing_in,
    missing_metrics,
    mostly_suffix,
    share_outcome,
)


@dataclass(frozen=True)
class SumEquals(Rule):
    """In each row, columns add up to a column, or to a number.

    For amounts that must reconcile, such as ``subtotal + tax = total``, or
    shares that add up to 100. Integers and decimals add exactly; a sum
    that does not fit its type makes its row invalid. Floats are compared
    up to float rounding: the difference storing and adding them can cause,
    which grows with their size, as ``ir.Near`` defines. Where the data
    rounds too, such as a total kept to the cent, give ``within=``, an
    absolute tolerance added to that. A row where a value is missing is
    skipped, and reported. To compare one column with another, use
    ``ColumnsEqual``.

    Example:
        ```python
        qa.rules.SumEquals(["subtotal", "tax"], "total")
        qa.rules.SumEquals(["card_pct", "gift_pct"], 100)
        qa.rules.SumEquals(["item_kg", "box_kg"], "shipped_kg", within=0.01)
        ```

    Attributes:
        columns: At least two columns to add, stored as a tuple.
        total: The column the sum must equal, or a number.
        within: For floats, a tolerance added to float rounding, such as
            0.005 for a total kept to the cent; None for float rounding
            alone. Integers and decimals are exact, and take none.
        mostly: The share of rows with every value that must add up, from
            0 to 1.
    """

    rule_type: ClassVar[str] = "sum_equals"
    revision: ClassVar[int] = 1
    columns: Sequence[str]
    total: str | int | float | Decimal
    within: int | float | None = None
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If ``columns`` is a single string, or ``total`` is
                neither a column name nor a number.
            ValueError: If there are fewer than two columns, one is given
                twice or is also the total, ``within`` is negative or not
                finite, or ``mostly`` is not between 0 and 1.
        """
        columns = check_columns("SumEquals", self.columns)
        object.__setattr__(self, "columns", columns)
        total = self.total
        if isinstance(total, bool) or not isinstance(
            total, str | int | float | Decimal
        ):
            raise TypeError(f"total must be a column name or a number, got {total!r}")
        if isinstance(total, str) and total in columns:
            raise ValueError(f"{total!r} is both added and the total")
        check_mostly(self.mostly)
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, undecided rows, rows that do not add up, invalid rows.

        Also counts, for each column, the skipped rows where it is missing.
        """
        undecided = self._condition().is_null()
        return {
            "rows": ir.row_count(),
            "undecided": ir.count_where(undecided),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
            **missing_metrics(undecided, self._read()),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose sum differs from the total; rows missing a value are skipped."""
        return ~self._condition()

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the rows with every value add up."""
        return share_outcome(
            values["rows"] - values["undecided"],
            values["failing"],
            self.mostly,
            "do not add up",
            unit="rows",
            skipped=values["undecided"],
            missing_columns=missing_in(values, self._read()),
            invalid=values.get("invalid", 0),
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        total = self.total if isinstance(self.total, str) else written(self.total)
        within = "" if self.within is None else f", within {written(self.within)}"
        suffix = mostly_suffix(self.mostly, of="rows")
        return (
            f"{' + '.join(self.columns)} = {total}{within}{suffix}. "
            "Rows missing any of these values are skipped."
        )

    def _condition(self) -> ir.Expr:
        first, *others = self.columns
        added: ir.Expr = ir.col(first)
        for name in others:
            added = added.add(ir.col(name))
        total = (
            ir.col(self.total) if isinstance(self.total, str) else ir.lit(self.total)
        )
        # near compares integers and decimals exactly, floats up to rounding.
        return added.near(total, within=self.within)

    def _read(self) -> tuple[str, ...]:
        """The columns the rule reads: those it adds, then the total's."""
        total = (self.total,) if isinstance(self.total, str) else ()
        return (*self.columns, *total)
