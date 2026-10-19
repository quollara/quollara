"""Helpers shared by rules that judge values and tolerate failures with mostly."""

from __future__ import annotations

from quollara.core.rule import Outcome


def check_mostly(mostly: float) -> None:
    """Validates a ``mostly`` threshold.

    Raises:
        ValueError: If ``mostly`` is not between 0 and 1.
    """
    if not 0 <= mostly <= 1:
        raise ValueError(f"mostly must be between 0 and 1, got {mostly}")


def share_outcome(
    judged: int, failing: int, mostly: float, problem: str, *, unit: str = "values"
) -> Outcome:
    """Decides a rule that passes when the share of passing items is high enough.

    Args:
        judged: How many values or rows were judged (nulls excluded).
        failing: How many of them failed.
        mostly: The share that must pass, from 0 to 1.
        problem: What the failing items do, for the message, such as
            "do not match".
        unit: What was judged, for the message: "values" or "rows".

    Returns:
        The outcome, with the passing share as the observed value. With
        nothing to judge, a vacuous pass.
    """
    if judged == 0:
        return Outcome.vacuous_pass(f"no non-null {unit} to check")
    share = (judged - failing) / judged
    return Outcome.passed_if(
        share >= mostly,
        observed=share,
        expected=mostly,
        failing_count=failing,
        message=f"{failing:,} of {judged:,} {unit} {problem}",
    )


def mostly_suffix(mostly: float, of: str = "non-null values") -> str:
    """Returns ``" in at least 98% of non-null values"``, or "" when mostly is 1."""
    return "" if mostly == 1 else f" in at least {mostly * 100:g}% of {of}"
