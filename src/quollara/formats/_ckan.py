"""CKAN datastore interpretation, composed from the shared CSV reader."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import pyarrow as pa

from quollara.core.format import ReadResult
from quollara.formats import Csv


class CkanDatastore:
    """Interprets a CKAN dump using already-resolved datastore metadata.

    This reader performs no portal calls. Its caller supplies the declared
    fields, acquires the dump, and verifies snapshot consistency. The shared
    CSV reader handles decoding and values; this adapter applies CKAN's
    type defaults and removes the synthetic ``_id`` column.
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
        self._csv = Csv(schema={**declared, **(schema or {})}, null_values=null_values)

    def read(self, path: Path) -> ReadResult:
        """Reads a verified dump and removes CKAN's synthetic identifier.

        Args:
            path: A stable local copy of the dump, supplied by the source.

        Returns:
            Typed business columns, the input data-record count, and resolved
            CSV interpretation details identifying the CKAN default reader.

        Raises:
            SourceError: If the shared CSV reader cannot parse the complete
                dump or a value does not fit its resolved type.
        """
        parsed = self._csv.read(path)
        table = parsed.table
        if "_id" in table.column_names:
            table = table.drop_columns(["_id"])
        return ReadResult(
            table=table,
            data_record_count=parsed.data_record_count,
            details={**parsed.details, "reader": "ckan_datastore"},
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
