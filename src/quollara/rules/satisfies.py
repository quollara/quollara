"""The Satisfies rule: rows satisfy a condition across columns."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import KW_ONLY, dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.core.words import in_words
from quollara.rules._validity import check_mostly, mostly_suffix, share_outcome


@dataclass(frozen=True)
class Satisfies(Rule):
    """Every row satisfies a condition, or at least a share of rows do.

    For comparisons a column rule can't make, such as one column against
    another. Build the condition with the comparison methods, ``.eq()``,
    ``.near()``, ``.ge()``, ``.is_in()``, and the like, joined with ``&`` and ``|``.

    A row where the condition can't be decided, because a value it needs is
    missing, is skipped, and reported with the columns that were missing;
    use ``NotNull`` to require a value. To check only some rows, give
    ``where=``.

    Example:
        ```python
        c = ir.col
        qa.rules.Satisfies(c("shipped_at").ge(c("created_at")))
        qa.rules.Satisfies(c("quantity").gt(0), where=c("status").eq("paid"))
        ```

    Attributes:
        condition: The condition every row must satisfy, a Boolean expression.
        mostly: The share of checked rows that must satisfy it, from 0 to 1.
    """

    rule_type: ClassVar[str] = "satisfies"
    revision: ClassVar[int] = 1
    condition: ir.Expr
    _: KW_ONLY
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            TypeError: If ``condition`` is not a Quollara expression, such as the
                bool that Python's ``==`` gives.
            ValueError: If ``mostly`` is not between 0 and 1.
        """
        ir.validate(self.condition, ir.Expr)
        check_mostly(self.mostly)

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts valid rows, failing and undecided ones, and invalid rows.

        Also counts, for each column the condition uses, the undecided rows
        where that column is missing, to say which were.
        """
        undecided = self.condition.is_null()
        metrics: dict[str, ir.Agg] = {
            "rows": ir.row_count(),
            "failing": ir.count_where(self.failing_rows()),
            "undecided": ir.count_where(undecided),
            "invalid": ir.count_invalid(),
        }
        for index, value in enumerate(ir.referenced_values(self.condition)):
            missing = undecided & value.is_null()
            metrics[f"missing_{index}"] = ir.count_where(missing)
        return metrics

    def failing_rows(self) -> ir.Expr:
        """Rows where the condition is false; undecided rows are skipped."""
        return ~self.condition

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the checked rows satisfy it."""
        rows, undecided = values["rows"], values["undecided"]
        columns = self._columns()
        missing = [c for i, c in enumerate(columns) if values[f"missing_{i}"]]
        return share_outcome(
            rows - undecided,
            values["failing"],
            self.mostly,
            "do not satisfy it",
            unit="rows",
            skipped=undecided,
            # A condition is only undecided where a value it needs is missing.
            missing_columns=missing or columns,
            invalid=values.get("invalid", 0),
        )

    def describe(self) -> str:
        """Returns the condition in words, for reports."""
        return (
            f"{in_words(self.condition)}{mostly_suffix(self.mostly, of='rows')}. "
            "Rows are skipped if a missing value leaves the condition undecided."
        )

    def _columns(self) -> tuple[str, ...]:
        return tuple(
            value.name if isinstance(value, ir.Col) else str(value)
            for value in ir.referenced_values(self.condition)
        )
