"""What InSet and NotInSet share: one column's values, or combinations."""

from __future__ import annotations

import functools
import operator
from collections.abc import Mapping, Sequence
from typing import Any

from quollara.core import ir
from quollara.core.rule import Outcome
from quollara.core.words import written
from quollara.rules._validity import check_columns, listed, set_values, share_outcome

type Columns = str | Sequence[str]
type Values = Sequence[ir.LiteralValue] | Sequence[Sequence[ir.LiteralValue]]


def stored(
    rule: str, column: Columns, values: Values, kind: str
) -> tuple[str | tuple[str, ...], tuple[Any, ...]]:
    """Validates and stores a set rule's column and values.

    Args:
        rule: The rule's name, for messages.
        column: One column, or several, whose combinations are checked.
        values: The values, or for several columns the combinations, each
            with one value per column.
        kind: What the values are, for messages, such as ``"allowed"``.

    Returns:
        The column, or the columns as a tuple; the values as a tuple, each
        combination a tuple.

    Raises:
        TypeError: If ``values`` is a single string, or a combination is not
            a list or tuple.
        ValueError: If there are no values, fewer than two columns in a
            list, a column twice, a combination of another size, or a value
            that is None.
    """
    stored_values = set_values(rule, values, kind)
    if isinstance(column, str):
        return column, stored_values
    columns = check_columns(rule, column)
    combinations: list[tuple[ir.LiteralValue, ...]] = []
    for combination in stored_values:
        if isinstance(combination, str | bytes) or not isinstance(
            combination, list | tuple
        ):
            raise TypeError(
                f"{rule} over {len(columns)} columns takes combinations, each a "
                f"tuple of {len(columns)} values, such as {_example(columns)}"
            )
        if len(combination) != len(columns):
            raise ValueError(
                f"{rule} over {len(columns)} columns takes combinations of "
                f"{len(columns)} values; got {len(combination)}"
            )
        if any(value is None for value in combination):
            raise ValueError(
                f"a combination cannot hold None; use NotNull to require the "
                f"{', '.join(columns)} values"
            )
        combinations.append(tuple(combination))
    return columns, tuple(combinations)


def listed_in(column: str | tuple[str, ...], values: tuple[Any, ...]) -> ir.Expr:
    """Returns the condition that is true where a row's value is listed.

    For several columns, where every column equals its value of a listed
    combination; null where a column is missing and the rest do not decide.
    """
    if isinstance(column, str):
        return ir.col(column).is_in(values)
    # In one order whatever the order given, so the check's version does not
    # depend on it, as is_in's values do not.
    values = tuple(sorted(values, key=_order))
    return functools.reduce(
        operator.or_,
        (
            functools.reduce(
                operator.and_,
                (
                    ir.col(name).eq(value)
                    for name, value in zip(column, combination, strict=True)
                ),
            )
            for combination in values
        ),
    )


def present(column: str | tuple[str, ...]) -> ir.Expr:
    """Returns the condition that is true where every column has a value."""
    names = (column,) if isinstance(column, str) else column
    return functools.reduce(
        operator.and_, (ir.col(name).is_not_null() for name in names)
    )


def metrics(column: str | tuple[str, ...], failing: ir.Expr) -> dict[str, ir.Agg]:
    """Counts valid rows, those with every value, failing ones, and invalid rows.

    For several columns, also counts the rows where each column is missing,
    to say which were.
    """
    found: dict[str, ir.Agg] = {
        "rows": ir.row_count(),
        "values": (
            ir.count(ir.col(column))
            if isinstance(column, str)
            else ir.count_where(present(column))
        ),
        "failing": ir.count_where(failing),
        "invalid": ir.count_invalid(),
    }
    if not isinstance(column, str):
        for index, name in enumerate(column):
            found[f"missing_{index}"] = ir.count_where(ir.col(name).is_null())
    return found


def decided(
    column: str | tuple[str, ...],
    values: Mapping[str, Any],
    mostly: float,
    problem: str,
) -> Outcome:
    """Decides a set rule from its metrics; rows missing a value are skipped."""
    if isinstance(column, str):
        missing: tuple[str, ...] = (column,)
        unit = "values"
    else:
        missing = tuple(
            name for index, name in enumerate(column) if values[f"missing_{index}"]
        )
        unit = "rows"
    return share_outcome(
        values["values"],
        values["failing"],
        mostly,
        problem,
        unit=unit,
        skipped=values["rows"] - values["values"],
        missing_columns=missing,
        invalid=values.get("invalid", 0),
    )


def subject(column: str | tuple[str, ...]) -> str:
    """Returns what a set rule's sentence is about: a column, or a tuple of them."""
    return column if isinstance(column, str) else f"({', '.join(column)})"


def written_values(column: str | tuple[str, ...], values: tuple[Any, ...]) -> str:
    """Returns up to five values, or combinations, as written."""
    if isinstance(column, str):
        return listed(values)
    return listed(values, write=_combination)


def written_value(column: str | tuple[str, ...], value: Any) -> str:
    """Returns one value, or one combination, as written."""
    return written(value) if isinstance(column, str) else _combination(value)


def _order(combination: tuple[Any, ...]) -> tuple[tuple[str, str], ...]:
    # Values of different types do not order with each other; their type
    # and text do.
    return tuple((type(value).__name__, repr(value)) for value in combination)


def _combination(values: tuple[Any, ...]) -> str:
    return f"({', '.join(written(value) for value in values)})"


def _example(columns: tuple[str, ...]) -> str:
    return f"({', '.join('...' for _ in columns)})"
