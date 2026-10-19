"""The Unique rule: no two rows share a value, or a key across columns."""

from __future__ import annotations

import functools
import operator
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules._validity import check_mostly, mostly_suffix, share_outcome


@dataclass(frozen=True)
class Unique(Rule):
    """No two rows share a value, or a key across several columns.

    Rows with a null in any key column are ignored: missing values are for
    ``NotNull``. Every row whose key appears more than once fails, so a
    duplicated pair counts as two failing rows.

    Example::

        qa.rules.Unique("Licence No.")
        qa.rules.Unique(["Category", "Licence No."])

    Attributes:
        columns: The key column, or key columns, stored as a tuple.
        mostly: The share of rows with a non-null key whose key is unique,
            from 0 to 1.
    """

    rule_type: ClassVar[str] = "unique"
    columns: str | Sequence[str]
    mostly: float = 1.0

    def __post_init__(self) -> None:
        """Validates the rule when it is created.

        Raises:
            ValueError: If no column is given, a column name is empty, or
                ``mostly`` is not between 0 and 1.
        """
        columns = (
            (self.columns,) if isinstance(self.columns, str) else tuple(self.columns)
        )
        if not columns:
            raise ValueError("Unique needs at least one column")
        object.__setattr__(self, "columns", columns)
        check_mostly(self.mostly)
        self.failing_rows()

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Counts the rows with a non-null key, and those whose key repeats."""
        keyed = functools.reduce(
            operator.and_, (key.is_not_null() for key in self._keys())
        )
        return {
            "keyed": ir.count_where(keyed),
            "duplicated": ir.count_where(self.failing_rows()),
        }

    def failing_rows(self) -> ir.Expr:
        """Rows whose key appears in another row; rows with a null key never fail."""
        return ir.is_duplicated(*self._keys())

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least ``mostly`` of the keyed rows have a unique key."""
        return share_outcome(
            values["keyed"],
            values["duplicated"],
            self.mostly,
            "have a duplicate",
            unit="rows",
        )

    def describe(self) -> str:
        """Returns the rule as a sentence, for reports."""
        columns = tuple(self.columns)
        if len(columns) == 1:
            subject = columns[0]
        else:
            subject = f"the combination of {', '.join(columns[:-1])} and {columns[-1]}"
        return f"{subject} is unique{mostly_suffix(self.mostly, of='rows')}"

    def _keys(self) -> tuple[ir.Col, ...]:
        return tuple(ir.col(name) for name in self.columns)
