"""The DateFormat rule: text is a date written in a format."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import date_formats, ir
from quollara.core.rule import Outcome, Rule
from quollara.rules._validity import (
    check_mostly,
    mostly_suffix,
    share_outcome,
    skips_missing,
)


@dataclass(frozen=True)
class DateFormat(Rule):
    """A text column's values are dates written in a format.

    A value passes where it has the format's exact shape, each part is in
    its range, and its day is a real day of its month and year, the same on
    every runtime: ``31/09/2026`` is not a date written ``DD/MM/YYYY``, and
    neither is `` 01/09/2026`` with a space. Rows where the column is
    missing are skipped, and reported; use ``NotNull`` to require a value.
    A column read with a declared date type is a date already: this rule is
    for text.

    Example:
        ```python
        qa.rules.DateFormat("order_date", "%d/%m/%Y")
        qa.rules.DateFormat("created_at", "%Y-%m-%dT%H:%M:%S")
        ```

    Attributes:
        column: The text column to check.
        format: Fixed-width directives, ``%Y`` (four digits), ``%m``,
            ``%d``, ``%H``, ``%M`` and ``%S`` (two each), and ``%%``, with
            letters, spaces and ``- / . : , _`` between them;
            ``%Y-%m-%d`` by default.
        mostly: The share of present values that must be such dates, from 0
            to 1.
    """

    rule_type: ClassVar[str] = "date_format"
    revision: ClassVar[int] = 1
    column: str
    format: str = "%Y-%m-%d"
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the format and ``mostly`` when the rule is created.

        Raises:
            TypeError: If ``format`` is not text.
            ValueError: If the format is not supported, or ``mostly`` is not
                between 0 and 1.
        """
        date_formats.layout(self.format)
        check_mostly(self.mostly)

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, present values, those not such dates, and invalid rows."""
        return {
            "rows": ir.row_count(),
            "values": ir.count(ir.col(self.column)),
            "failing": ir.count_where(self.failing_rows()),
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose value is not a date in the format; missing ones are skipped."""
        return ~ir.col(self.column).is_valid_date(format=self.format)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the present values are such dates."""
        written = date_formats.layout(self.format).written
        return share_outcome(
            values["values"],
            values["failing"],
            self.mostly,
            f"are not dates written {written}",
            skipped=values["rows"] - values["values"],
            missing_columns=(self.column,),
            invalid=values.get("invalid", 0),
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        written = date_formats.layout(self.format).written
        return (
            f"{self.column} is a date written {written}{mostly_suffix(self.mostly)}. "
            f"{skips_missing(self.column)}"
        )
