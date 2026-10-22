"""The contract between byte sources and format readers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Protocol, runtime_checkable

import pyarrow as pa


@dataclass(frozen=True, slots=True, eq=False)
class ReadResult:
    """A complete interpretation of one payload, independent of its location.

    Attributes:
        table: The interpreted table, retained without copying or conversion.
        details: Resolved interpretation options, copied into an immutable
            mapping of strings to strings for snapshot provenance.
        unreadable_columns: Columns that could not be read as declared, with
            why. The table holds their values as text, and checks that read
            them are errors. Copied into an immutable mapping.
    """

    table: pa.Table
    details: Mapping[str, str] = field(default_factory=dict)
    unreadable_columns: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validates and copies interpretation details.

        Raises:
            TypeError: If details or unreadable columns do not map strings to
                strings.
            ValueError: If a detail key is empty.
        """
        details = dict(self.details)
        for key, value in details.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("format details must map strings to strings")
            if not key:
                raise ValueError("format detail keys must be non-empty")
        object.__setattr__(self, "details", MappingProxyType(details))
        unreadable = dict(self.unreadable_columns)
        for name, reason in unreadable.items():
            if not isinstance(name, str) or not isinstance(reason, str):
                raise TypeError("unreadable columns must map names to reasons")
        object.__setattr__(self, "unreadable_columns", MappingProxyType(unreadable))


@runtime_checkable
class Format(Protocol):
    """Interprets a locally available payload without fetching source data.

    A source acquires and verifies the bytes, selects archive content, then
    calls its reader. Readers have no network, source-location, or runtime
    responsibilities.
    """

    def read(self, path: Path) -> ReadResult:
        """Reads a complete payload and records how it was interpreted.

        Args:
            path: Local payload path, available for the duration of this call.

        Returns:
            The table and interpretation details.

        Raises:
            SourceError: If the payload cannot be interpreted completely.
        """
        ...
