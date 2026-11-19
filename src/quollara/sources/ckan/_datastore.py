"""CKAN datastore interpretation, composed from the shared CSV reader."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import pyarrow as pa

from quollara.core.format import ReadResult
from quollara.core.parse import Declared
from quollara.formats import Csv


class CkanDatastore:
    """Reads a CKAN datastore dump with the types the portal declares.

    It reads the dump as CSV, every column as text, declares CKAN's types,
    and drops CKAN's own ``_id`` column. A ``numeric`` value is read as
    ``float64`` only if no digit changes; one that would change is invalid,
    as any value its type cannot hold is. It contacts nothing: the source
    supplies the declared fields and the dump.
    """

    def __init__(
        self,
        fields: Sequence[tuple[str, str]],
        *,
        schema: Mapping[str, pa.DataType] | None = None,
        null_values: Sequence[str] = (),
    ) -> None:
        """Binds the default interpretation to metadata without reading data.

        Args:
            fields: Column names and CKAN/PostgreSQL type names from the
                datastore metadata, including ``_id`` when present.
            schema: Explicit types that override the declared defaults.
            null_values: Additional CSV missing-value markers.

        Raises:
            TypeError: If a schema type or missing-value configuration is
                invalid for the shared CSV reader.
        """
        declared = {name: _arrow_type(kind) for name, kind in fields}
        explicit = dict(schema or {})
        self._types = {**declared, **explicit}
        # Undeclared numeric columns are read into float64 only where no
        # digit changes, so that no value is rounded on the way.
        self._numeric = tuple(
            name
            for name, kind in fields
            if kind.lower() == "numeric" and name not in explicit
        )
        self._csv = Csv(schema=self._types, null_values=null_values)

    def read(self, path: Path) -> ReadResult:
        """Reads a verified dump and removes CKAN's synthetic identifier.

        Args:
            path: A stable local copy of the dump, supplied by the source.

        Returns:
            The business columns as text, each with its declared type in
            ``declared``, and resolved CSV interpretation details
            identifying the CKAN default reader.

        Raises:
            SourceError: If the shared CSV reader cannot parse the complete
                dump.
        """
        parsed = self._csv.read(path)
        table = parsed.table
        if "_id" in table.column_names:
            table = table.drop_columns(["_id"])
        declared = {
            name: (
                Declared(pa.float64(), exact=True, helps=_NUMERIC)
                if name in self._numeric
                else how
            )
            for name, how in parsed.declared.items()
            if name in table.column_names
        }
        details = {**parsed.details, "reader": "ckan_datastore"}
        untyped = (parsed.untyped & set(table.column_names)) - declared.keys()
        return ReadResult(table, details, declared, untyped)


_NUMERIC = (
    "Float64, the type for CKAN's numeric, would round it. Declare its type "
    "in schema=: pa.float64() to accept the rounding, a pa.decimal128 with "
    "enough digits, or pa.string() to keep the text."
)


def _arrow_type(ckan_type: str) -> pa.DataType:
    # Preserve existing CKAN defaults; unrecognized types remain text rather
    # than being guessed from values. Callers can override any declared type.
    match ckan_type.lower():
        case "int" | "int2" | "int4" | "int8" | "integer" | "smallint" | "bigint":
            return pa.int64()
        case "float4" | "float8" | "real" | "double precision" | "numeric":
            return pa.float64()
        case "bool" | "boolean":
            return pa.bool_()
        case "date":
            return pa.date32()
        case "timestamp":
            return pa.timestamp("us")
        case "timestamptz":
            return pa.timestamp("us", tz="UTC")
        case "time":
            return pa.time64("us")
        case _:
            return pa.string()
