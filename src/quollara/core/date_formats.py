"""Date formats: how a date, or a date and time, is written as text.

A format is made of fixed-width directives and literal characters, so every
part of a date is at a known position. Every runtime checks text against a
format the same way: its shape, each part's range, and, where it has a day,
that the year, month and day are a real calendar date. No engine parses the
format itself, since engines read formats differently.

Directives:

- ``%Y``: a year, four digits, from 0001 to 9999;
- ``%m``: a month, 01 to 12; ``%d``: a day, 01 to 31, a real day of its
  month and year;
- ``%H``: an hour, 00 to 23; ``%M``: a minute, and ``%S``: a second, 00
  to 59;
- ``%%``: a percent sign.

A format holds ``%Y``, and ``%m`` where it holds ``%d``; each directive at
most once. Its other characters are letters, spaces, and ``- / . : , _``.
Two-digit years and month or day names are refused: one guesses a century,
the other depends on a language.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

_PARTS = {
    "Y": ("[0-9]{4}", 4, "YYYY"),
    "m": ("(0[1-9]|1[0-2])", 2, "MM"),
    "d": ("(0[1-9]|[12][0-9]|3[01])", 2, "DD"),
    "H": ("([01][0-9]|2[0-3])", 2, "hh"),
    "M": ("[0-5][0-9]", 2, "mm"),
    "S": ("[0-5][0-9]", 2, "ss"),
}

_LITERALS = re.compile(r"[A-Za-z \-/.:,_]")


@dataclass(frozen=True, slots=True)
class Layout:
    """Where each part of a format is, and the text a value must match.

    Attributes:
        format: The format, as written.
        pattern: An anchored regular expression for the whole text, with
            each part's range; it uses only digits in sets, groups of
            alternatives, and literal characters, which every engine reads
            alike.
        width: How many characters a value has.
        positions: Each directive's start, from 0, by its letter.
        literals: The literal characters, by position.
        written: The format as people read it, such as ``DD/MM/YYYY``.
    """

    format: str
    pattern: str
    width: int
    positions: dict[str, int]
    literals: dict[int, str]
    written: str

    @property
    def has_date(self) -> bool:
        """Whether a value names a day, so its calendar date is checked."""
        return "d" in self.positions

    def part(self, text: str, directive: str) -> str:
        """Returns one part of a value, such as its year."""
        start = self.positions[directive]
        return text[start : start + _PARTS[directive][1]]


def layout(format: str) -> Layout:
    """Reads a format.

    Args:
        format: Such as ``"%d/%m/%Y"``.

    Returns:
        Where each part is, and the pattern values match.

    Raises:
        TypeError: If ``format`` is not text.
        ValueError: If the format uses a directive or character it cannot,
            repeats a directive, lacks ``%Y``, or has ``%d`` without ``%m``.
    """
    if not isinstance(format, str):
        raise TypeError(f"a date format is text, such as '%Y-%m-%d', got {format!r}")
    pattern, written = ["^"], []
    positions: dict[str, int] = {}
    literals: dict[int, str] = {}
    at = index = 0
    while index < len(format):
        character = format[index]
        if character == "%":
            directive = format[index + 1 : index + 2]
            index += 2
            if directive == "%":
                pattern.append("%")
                written.append("%")
                literals[at] = "%"
                at += 1
                continue
            if directive not in _PARTS:
                shown = f"%{directive}" if directive else "a % at the end"
                raise ValueError(
                    f"{shown} is not a date format directive here; use %Y, %m, %d, "
                    "%H, %M or %S, each of fixed width"
                )
            if directive in positions:
                raise ValueError(f"%{directive} appears more than once in {format!r}")
            regex, width, shown = _PARTS[directive]
            positions[directive] = at
            pattern.append(regex)
            written.append(shown)
            at += width
            continue
        if not _LITERALS.fullmatch(character):
            raise ValueError(
                f"{character!r} cannot be written in a date format; use letters, "
                "spaces, and - / . : , _ between the directives"
            )
        pattern.append("[.]" if character == "." else character)
        written.append(character)
        literals[at] = character
        at += 1
        index += 1
    if "Y" not in positions:
        raise ValueError(f"a date format needs a four-digit year, %Y; got {format!r}")
    if "d" in positions and "m" not in positions:
        raise ValueError(f"%d needs %m, so the date can be checked; got {format!r}")
    pattern.append("$")
    return Layout(format, "".join(pattern), at, positions, literals, "".join(written))


def is_written_as(text: str, format: Layout) -> bool:
    """Returns whether text is a date written in a format, by Quollara's rules.

    Args:
        text: The value.
        format: The format, as :func:`layout` reads it.

    Returns:
        True if the text has the format's exact shape, each part is in its
        range, the year is not 0000, and a day is a real day of its month.
    """
    if len(text) != format.width or not re.fullmatch(format.pattern[1:-1], text):
        return False
    if format.part(text, "Y") == "0000":
        return False
    if format.has_date:
        try:
            date(*(int(format.part(text, d)) for d in ("Y", "m", "d")))
        except ValueError:
            return False
    return True
