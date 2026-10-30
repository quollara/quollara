"""Helpers shared by rules that judge values and tolerate failures with mostly."""

from __future__ import annotations

from collections.abc import Sequence

from quollara.core.rule import Outcome, Unit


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
