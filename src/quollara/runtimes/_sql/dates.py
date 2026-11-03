"""``ir.IsValidDate`` as SQL: the same checks, in each engine's functions.

Every engine checks a value the same way: its length, its shape with each
part's range, a year other than 0000, and, where the format has a day, that
the year, month and day rebuilt as ``YYYY-MM-DD`` are a real date by the
engine's own calendar check. No engine reads the user's format.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from quollara.core.date_formats import Layout

# The parts whose range a LIKE cannot say, as numbers.
_RANGES = {"m": (1, 12), "d": (1, 31), "H": (0, 23), "M": (0, 59), "S": (0, 59)}


@dataclass(frozen=True, slots=True)
class DateSql:
    """How one engine writes the steps of a date format check.

    Attributes:
        length_is: The predicate that text has a number of characters.
        shape: The predicate that text has a layout's shape and ranges.
        part: The SQL of a part of text, from a 0-based start, of a width.
        text: A string literal.
        join: The SQL that joins strings.
        calendar: The predicate that ``YYYY-MM-DD`` text is a real date.
    """

    length_is: Callable[[str, int], str]
    shape: Callable[[str, Layout], str]
    part: Callable[[str, int, int], str]
    text: Callable[[str], str]
    join: Callable[[Sequence[str]], str]
    calendar: Callable[[str], str]


def written_as(value: str, layout: Layout, sql: DateSql) -> str:
    """Returns the predicate that a non-null value is a date in a layout.

    Args:
        value: The SQL of the text.
        layout: The format, as ``date_formats.layout`` reads it.
        sql: How the engine writes each step.

    Returns:
        Its checks joined with ``AND``, in the order above.
    """
    year = sql.part(value, layout.positions["Y"], 4)
    checks = [
        sql.length_is(value, layout.width),
        sql.shape(value, layout),
        f"{year} <> {sql.text('0000')}",
    ]
    if layout.has_date:
        iso = sql.join(
            [
                year,
                sql.text("-"),
                sql.part(value, layout.positions["m"], 2),
                sql.text("-"),
                sql.part(value, layout.positions["d"], 2),
            ]
        )
        checks.append(sql.calendar(iso))
    return " AND ".join(f"({check})" for check in checks)


def like_shape(
    value: str,
    layout: Layout,
    part: Callable[[str, int, int], str],
    number: Callable[[str], str],
    text: Callable[[str], str],
) -> str:
    """Returns a layout's shape for an engine without regular expressions.

    A ``LIKE`` with a digit set for each digit, then each part's range as a
    number, which reads null for text that is not one.

    Args:
        value: The SQL of the text.
        layout: The format.
        part: The SQL of a part of text, from a 0-based start, of a width.
        number: The SQL that reads text as a whole number, or null.
        text: A string literal.
    """
    shape = []
    digits = {
        position: directive
        for directive, start in layout.positions.items()
        for position in range(start, start + (4 if directive == "Y" else 2))
    }
    for position in range(layout.width):
        if position in digits:
            shape.append("[0-9]")
        else:
            character = layout.literals[position]
            # The characters LIKE gives a meaning are written as a set.
            shape.append(f"[{character}]" if character in "_%" else character)
    checks = [f"{value} LIKE {text(''.join(shape))}"]
    for directive, (low, high) in _RANGES.items():
        if directive in layout.positions:
            parsed = number(part(value, layout.positions[directive], 2))
            checks.append(f"{parsed} BETWEEN {low} AND {high}")
    return " AND ".join(checks)
