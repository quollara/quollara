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
        data_record_count: Number of input data records represented. This
            excludes format headers, even when the output includes them as
            diagnostic rows. Sources can use it to verify completeness.
        details: Resolved interpretation options, copied into an immutable
            mapping of strings to strings for snapshot provenance.
    """

    table: pa.Table
    data_record_count: int
    details: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validates record counts and copies interpretation details.

        Raises:
            TypeError: If the count is not an integer or details do not map
                strings to strings.
            ValueError: If the count is negative or a detail key is empty.
        """
        if isinstance(self.data_record_count, bool) or not isinstance(
            self.data_record_count, int
        ):
            raise TypeError("data_record_count must be an integer")
        if self.data_record_count < 0:
            raise ValueError("data_record_count must be non-negative")
        details = dict(self.details)
        for key, value in details.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("format details must map strings to strings")
            if not key:
                raise ValueError("format detail keys must be non-empty")
        object.__setattr__(self, "details", MappingProxyType(details))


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
            The table, input data-record count, and interpretation details.

        Raises:
            SourceError: If the payload cannot be interpreted completely.
        """
        ...
