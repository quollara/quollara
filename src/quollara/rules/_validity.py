"""Helpers shared by rules that judge values and tolerate failures with mostly."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from quollara.core import ir
from quollara.core.rule import Outcome, Unit
from quollara.core.words import written

_LISTED = 5


def check_mostly(mostly: float) -> None:
    """Validates a ``mostly`` threshold.

    Raises:
        ValueError: If ``mostly`` is not between 0 and 1.
    """
    if not 0 <= mostly <= 1:
        raise ValueError(f"mostly must be between 0 and 1, got {mostly}")


def share_outcome(
    judged: int,
    failing: int,
    mostly: float,
    problem: str,
    *,
    unit: str = "values",
    skipped: int = 0,
    missing_columns: Sequence[str] = (),
    invalid: int = 0,
) -> Outcome:
    """Decides a rule that passes when the share of passing items is high enough.

    Invalid rows count against it: they are in the share's denominator, as
    failing items are, and never pass.

    Args:
        judged: How many valid values or rows were judged; skipped and
            invalid rows are not.
        failing: How many of them failed.
        mostly: The share that must pass, from 0 to 1.
        problem: What the failing items do, for the message, such as
            "do not match".
        unit: What was judged, for the message: "values" or "rows".
        skipped: How many rows were skipped because a value was missing.
        missing_columns: The columns that were missing in the skipped rows.
        invalid: How many rows were invalid for the check.

    Returns:
        The outcome: the passing share of the judged and invalid rows,
        required to be at least ``mostly``, with the skipped rows. With
        nothing to judge and no invalid row, a vacuous pass.
    """
    columns = tuple(missing_columns) if skipped else ()
    if judged + invalid == 0:
        return Outcome.vacuous_pass(
            f"no {unit} to check", skipped=skipped, missing_columns=columns
        )
    share = (judged - failing) / (judged + invalid)
    message = (
        f"{failing} of {judged} {unit} {problem}" if judged else f"no valid {unit}"
    )
    return Outcome.within(
        share,
        minimum=mostly,
        unit=Unit.SHARE,
        failing=failing,
        skipped=skipped,
        missing_columns=columns,
        message=message,
    )


def mostly_suffix(mostly: float, of: str = "present values") -> str:
    """Returns ``" in at least 98% of present values"``, or "" when mostly is 1."""
    return "" if mostly == 1 else f" in at least {mostly * 100:g}% of {of}"


def skips_missing(columns: str | Sequence[str]) -> str:
    """Describes rules that skip a row if any of the given columns is missing."""
    if isinstance(columns, str):
        columns = (columns,)
    if len(columns) == 1:
        return f"Rows missing {columns[0]} are skipped."
    return "Rows missing any of these values are skipped."


def listed(values: Sequence[Any], write: Callable[[Any], str] = written) -> str:
    """Returns up to five values as written, then how many more there are.

    Args:
        values: The values a rule lists, such as an allowed set.
        write: How to write one value.

    Returns:
        Such as ``"'new', 'paid' and 3 more"``.
    """
    shown = ", ".join(write(value) for value in values[:_LISTED])
    if len(values) > _LISTED:
        shown += f" and {len(values) - _LISTED} more"
    return shown


def set_values[T](rule: str, values: Sequence[T], kind: str) -> tuple[T, ...]:
    """Validates and stores the values of a set rule, such as InSet's.

    Args:
        rule: The rule's name, for messages.
        values: The values the rule was given.
        kind: What the values are, for messages, such as ``"allowed"``.

    Returns:
        The values, as a tuple.

    Raises:
        TypeError: If ``values`` is a single string.
        ValueError: If ``values`` is empty.
    """
    if isinstance(values, str | bytes):
        raise TypeError(f"{rule} expects a collection of values, not a string")
    stored = tuple(values)
    if not stored:
        raise ValueError(f"{rule} needs at least one {kind} value")
    return stored


def check_columns(rule: str, columns: Sequence[str]) -> tuple[str, ...]:
    """Validates and stores the columns of a rule across several columns.

    Args:
        rule: The rule's name, for messages.
        columns: The columns, in order.

    Returns:
        The columns, as a tuple.

    Raises:
        TypeError: If ``columns`` is a single string, or holds anything but
            strings.
        ValueError: If there are fewer than two columns, or one is given
            twice.
    """
    if isinstance(columns, str):
        raise TypeError(f"{rule} takes a list of columns, not a string")
    stored = tuple(columns)
    if not all(isinstance(name, str) for name in stored):
        raise TypeError(f"{rule} takes column names, got {stored!r}")
    if len(stored) < 2:
        raise ValueError(f"{rule} needs at least two columns, got {len(stored)}")
    twice = sorted({name for name in stored if stored.count(name) > 1})
    if twice:
        raise ValueError(f"{rule} names {', '.join(map(repr, twice))} more than once")
    return stored


def missing_metrics(skipped: ir.Expr, columns: Sequence[str]) -> dict[str, ir.Agg]:
    """Counts, per column, the skipped rows where that column is missing.

    Args:
        skipped: The condition that is true where a rule skips a row.
        columns: The columns the rule reads, in order.

    Returns:
        A ``missing_<i>`` metric per column, read back by :func:`missing_in`.
    """
    return {
        f"missing_{index}": ir.count_where(skipped & ir.col(name).is_null())
        for index, name in enumerate(columns)
    }


def missing_in(values: Mapping[str, Any], columns: Sequence[str]) -> tuple[str, ...]:
    """Returns the columns that were missing in skipped rows, in order.

    Args:
        values: The computed metrics, with those of :func:`missing_metrics`.
        columns: The columns the rule reads, in order.
    """
    return tuple(
        name for index, name in enumerate(columns) if values[f"missing_{index}"]
    )


def joined(names: Sequence[str]) -> str:
    """Returns ``"a, b and c"``."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
