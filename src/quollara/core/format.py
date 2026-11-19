"""The contract between byte sources and format readers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Protocol, runtime_checkable

import pyarrow as pa

from quollara.core.parse import Declared


@dataclass(frozen=True, slots=True, eq=False)
class ReadResult:
    """A complete interpretation of one payload, independent of its location.

    Attributes:
        table: The interpreted table, retained without copying or conversion.
        details: Resolved interpretation options, copied into an immutable
            mapping of strings to strings for snapshot provenance.
        declared: Columns the table holds as text, each with the type its
            values are read as, as :mod:`quollara.core.parse` defines. A
            run reads them as that type; a value that does not fit makes
            only its row invalid. Copied into an immutable mapping.
        untyped: The text columns with no type of their own, as a CSV
            file's columns are unless the reader was told their types; a
            delivery's agreed schema then says how they are read. Empty for
            a format with types, as Parquet.
    """

    table: pa.Table
    details: Mapping[str, str] = field(default_factory=dict)
    declared: Mapping[str, Declared] = field(default_factory=dict)
    untyped: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        """Validates and copies interpretation details.

        Raises:
            TypeError: If details do not map strings to strings, or a
                declared column is not a text column of the table.
            ValueError: If a detail key is empty.
        """
        details = dict(self.details)
        for key, value in details.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("format details must map strings to strings")
            if not key:
                raise ValueError("format detail keys must be non-empty")
        object.__setattr__(self, "details", MappingProxyType(details))
        declared = check_declared(self.table.schema, self.declared)
        object.__setattr__(self, "declared", MappingProxyType(declared))
        untyped = frozenset(self.untyped)
        if untyped - set(self.table.column_names) or untyped & declared.keys():
            raise ValueError("untyped columns are undeclared columns of the table")
        object.__setattr__(self, "untyped", untyped)


def check_declared(
    schema: pa.Schema, declared: Mapping[str, Declared]
) -> dict[str, Declared]:
    """Checks that declared columns are text columns of a schema.

    Args:
        schema: The schema of the table as read.
        declared: The columns read as text, with how each is read.

    Returns:
        A copy of ``declared``.

    Raises:
        TypeError: If a declared column is missing, not text, or not
            described by a ``Declared``.
    """
    copied = dict(declared)
    for name, how in copied.items():
        if not isinstance(how, Declared):
            raise TypeError(f"declared column {name!r} is not described by Declared")
        text = name in schema.names and (
            pa.types.is_string(schema.field(name).type)
            or pa.types.is_large_string(schema.field(name).type)
            or pa.types.is_string_view(schema.field(name).type)
        )
        if not text:
            raise TypeError(f"declared column {name!r} is not a text column")
    return copied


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
