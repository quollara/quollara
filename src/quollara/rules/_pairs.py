"""What ColumnsAscending and ColumnsEqual share: comparing the values present."""

from __future__ import annotations

import functools
import itertools
import operator
from collections.abc import Callable, Mapping
from typing import Any

from quollara.core import ir
from quollara.core.rule import Outcome
from quollara.rules._validity import missing_in, missing_metrics, share_outcome


def decided(columns: tuple[str, ...]) -> ir.Expr:
    """Returns the condition that is true where at least two values are present."""
    present = (ir.col(name).is_not_null() for name in columns)
    return ir.count_true(*present).ge(2)


def failing(
    columns: tuple[str, ...], wrong: Callable[[ir.Expr, ir.Expr], ir.Expr]
) -> ir.Expr:
    """Returns the condition that is true where a pair of present values is wrong.

    Every pair is compared, earlier column first, not only neighbours, so a
    missing value between two others leaves their pair judged. A pair with
    a missing value is not judged.
    """
    pairs = itertools.combinations(columns, 2)
    return functools.reduce(
        operator.or_, (wrong(ir.col(a), ir.col(b)) for a, b in pairs)
    )


def metrics(columns: tuple[str, ...], failing_rows: ir.Expr) -> dict[str, ir.Agg]:
    """Counts valid rows, those with two values or more, failing ones, invalid rows.

    Also counts, for each column, the skipped rows where it is missing.
    """
    return {
        "rows": ir.row_count(),
        "decided": ir.count_where(decided(columns)),
        "failing": ir.count_where(failing_rows),
        "invalid": ir.count_invalid(),
        **missing_metrics(~decided(columns), columns),
    }


def outcome(
    columns: tuple[str, ...], values: Mapping[str, Any], mostly: float, problem: str
) -> Outcome:
    """Decides from the rows with two values or more; the others are skipped."""
    return share_outcome(
        values["decided"],
        values["failing"],
        mostly,
        problem,
        unit="rows",
        skipped=values["rows"] - values["decided"],
        missing_columns=missing_in(values, columns),
        invalid=values.get("invalid", 0),
    )


def which(columns: tuple[str, ...]) -> str:
    """Says which values a sentence compares."""
    return "where both are present" if len(columns) == 2 else "for the values present"
