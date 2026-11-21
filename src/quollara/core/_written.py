"""How a value a user wrote is shown in words, depending on nothing else."""

from __future__ import annotations


def written(value: object) -> str:
    r"""Returns a value as a description shows it: as the user wrote it.

    Text is quoted but never escaped, so a pattern such as ``^[0-9]{3}$`` reads
    exactly as it was given, and can be copied back. Other values appear as
    they print: ``2026-01-01``, ``12.50``, ``True``.

    Args:
        value: A pattern, an allowed value, or a bound.

    Returns:
        Text in single quotes (double quotes if it contains a single quote),
        or any other value's string form.
    """
    if isinstance(value, str):
        quote = '"' if "'" in value and '"' not in value else "'"
        return f"{quote}{value}{quote}"
    return str(value)
