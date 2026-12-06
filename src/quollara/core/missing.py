"""What counts as missing: the team's definition, declared once for a suite.

A value with no value is always missing. A suite's ``missing=`` says what
else is, for every check of the suite, so no two checks can disagree about a
row, and reports only ever say "missing". The list for every column takes
kinds of value, which are never data in disguise; a column's own list also
takes values, such as ``-999`` or ``"N/A"``, and replaces the general one for
that column.

Example:
    ```python
    qa.Suite("prices", dataset=..., checks=[...])  # missing: no value, or NaN
    qa.Suite("scores", dataset=..., missing=[], checks=[...])  # NaN is a value
    qa.Suite(
        "prices",
        dataset=...,
        missing=qa.Missing([qa.NAN], price=[qa.NAN, -999], status=["N/A"]),
        checks=[...],
    )
    ```
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from quollara.core._written import written

__all__ = ["EMPTY", "NAN", "Kind", "Missing"]


@dataclass(frozen=True, slots=True)
class Kind:
    """A kind of value that can count as missing in every column of its type.

    Attributes:
        code: Its name in records, such as ``"not_a_number"``.
        words: Its name in reports, such as ``"not a number"``.
    """

    code: str
    words: str

    def __repr__(self) -> str:
        """Returns the constant's name, as code writes it."""
        return f"qa.{_NAMES[self.code]}"


NAN = Kind("not_a_number", "not a number")
"""A floating-point NaN, in number columns. Missing by default."""

EMPTY = Kind("empty_text", "empty text")
"""Text with no characters, ``""``, in text columns; ``" "`` is not empty."""

_KINDS = {kind.code: kind for kind in (NAN, EMPTY)}
_NAMES = {"not_a_number": "NAN", "empty_text": "EMPTY"}
_VALUES = (bool, int, float, Decimal, str, date, datetime, time, timedelta)

type Marker = (
    Kind | bool | int | float | Decimal | str | date | datetime | time | timedelta
)
"""A kind of value, or a value, that counts as missing."""


@dataclass(frozen=True, init=False)
class Missing:
    """What counts as missing besides no value, for every check of a suite.

    Attributes:
        kinds: The kinds of value that are missing in every column, such as
            ``(qa.NAN,)``.
        columns: Each column with a definition of its own: the kinds and
            values that are missing in it, replacing ``kinds``.
    """

    kinds: tuple[Kind, ...]
    columns: Mapping[str, tuple[Marker, ...]]

    def __init__(
        self, kinds: Iterable[Kind] = (NAN,), /, **columns: Sequence[Marker]
    ) -> None:
        """Declares what counts as missing.

        Args:
            kinds: The kinds of value that are missing in every column:
                ``qa.NAN``, ``qa.EMPTY``, both, or none. ``qa.NAN`` by
                default.
            **columns: For a column, the kinds and values that are missing
                in it, such as ``price=[qa.NAN, -999]``. A column whose name
                is not a Python name is given as ``**{"unit price": [...]}``.

        Raises:
            TypeError: If ``kinds`` holds a value, which could be data in
                another column, or a column's list holds what is not a kind
                or a value.
            ValueError: If a column's name is empty, or a value is a NaN,
                which ``qa.NAN`` says.
        """
        general = _unique(self._kinds(kinds))
        named: dict[str, tuple[Marker, ...]] = {}
        for name, markers in columns.items():
            if not name:
                raise ValueError("missing=: a column's name must not be empty")
            named[name] = _unique(_markers(name, markers))
        object.__setattr__(self, "kinds", general)
        object.__setattr__(self, "columns", MappingProxyType(named))

    @staticmethod
    def _kinds(kinds: Iterable[Kind]) -> list[Kind]:
        if isinstance(kinds, str | Kind):
            raise TypeError("missing= takes a list of kinds, such as [qa.NAN]")
        found = []
        for kind in kinds:
            if not isinstance(kind, Kind):
                raise TypeError(
                    f"missing=: {written(kind)} looks like data: name the "
                    f"columns it means missing in, such as "
                    f"qa.Missing([qa.NAN], price=[qa.NAN, {written(kind)}])"
                )
            found.append(kind)
        return found

    @classmethod
    def of(cls, value: Missing | Iterable[Kind]) -> Missing:
        """Returns a suite's ``missing=`` as a definition; a list is its kinds.

        Raises:
            TypeError: If the value is neither.
        """
        if isinstance(value, Missing):
            return value
        if isinstance(value, str) or not isinstance(value, Iterable):
            raise TypeError(
                "missing= is a list of kinds, such as [qa.NAN], or qa.Missing(...)"
            )
        return cls(value)

    def of_column(self, name: str) -> tuple[Marker, ...]:
        """What is missing in a column, besides no value."""
        return self.columns.get(name, self.kinds)

    def values(self, name: str) -> tuple[Any, ...]:
        """The values that are missing in a column, without its kinds."""
        return tuple(m for m in self.of_column(name) if not isinstance(m, Kind))

    def differs(self, name: str) -> bool:
        """True if what is missing in a column is not the default."""
        return self.of_column(name) != Missing().of_column(name)

    def words(self) -> list[tuple[str, str]]:
        """What is missing, in words: for every column, then each column of its own."""
        lines = [("", _sentence(self.kinds))]
        lines += [(name, _sentence(markers)) for name, markers in self.columns.items()]
        return lines

    def to_dict(self) -> dict[str, Any]:
        """Returns the definition as a JSON-compatible dictionary."""
        return {
            "kinds": [kind.code for kind in self.kinds],
            "columns": {
                name: [_recorded(marker) for marker in markers]
                for name, markers in self.columns.items()
            },
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Missing:
        """Restores a definition from ``to_dict``.

        Raises:
            ValueError: If a kind or a value is not as recorded.
        """
        kinds = [_KINDS[code] for code in data["kinds"]]
        columns = {
            name: [_restored(item) for item in markers]
            for name, markers in data["columns"].items()
        }
        return cls(kinds, **columns)


def _markers(name: str, markers: Sequence[Marker]) -> list[Marker]:
    if isinstance(markers, str | Kind) or not isinstance(markers, Iterable):
        raise TypeError(f"missing=: {name}'s markers are a list, such as [qa.NAN]")
    found: list[Marker] = []
    for marker in markers:
        if isinstance(marker, float) and math.isnan(marker):
            raise ValueError(f"missing=: write a NaN in {name} as qa.NAN")
        if not isinstance(marker, (Kind, *_VALUES)):
            raise TypeError(
                f"missing=: {name}'s markers are qa.NAN, qa.EMPTY or values, "
                f"got {type(marker).__name__}"
            )
        found.append(marker)
    return found


def _unique[M](markers: list[M]) -> tuple[M, ...]:
    # Equal values once, keeping their order; a bool is never an int here.
    kept: list[M] = []
    for marker in markers:
        if not any(type(seen) is type(marker) and seen == marker for seen in kept):
            kept.append(marker)
    return tuple(kept)


def _sentence(markers: Sequence[Marker]) -> str:
    words = ["no value"] + [
        marker.words if isinstance(marker, Kind) else written(marker)
        for marker in markers
    ]
    if len(words) == 1:
        return words[0]
    return ", ".join(words[:-1]) + f", or {words[-1]}"


def _recorded(marker: Marker) -> dict[str, Any]:
    # A kind by its code; a value as exact text with its type, as a slice's.
    from quollara.core.result import _text, _type_of

    if isinstance(marker, Kind):
        return {"kind": marker.code}
    return {"value": _text(marker), "type": _type_of(marker)}


def _restored(item: Mapping[str, Any]) -> Marker:
    from quollara.core.record import _decode

    if "kind" in item:
        return _KINDS[item["kind"]]
    value = _decode(item["value"], item["type"])
    assert value is not None
    return value
