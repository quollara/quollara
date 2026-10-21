"""CKAN datastore interpretation, composed from the shared CSV reader."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from quollara.core.errors import SourceError
from quollara.core.format import ReadResult
from quollara.formats import Csv


class CkanDatastore:
    """Interprets a CKAN dump using already-resolved datastore metadata.

    This reader performs no portal calls. Its caller supplies the declared
    fields, acquires the dump, and verifies snapshot consistency. The shared
    CSV reader handles decoding and values; this adapter applies CKAN's
    type defaults and removes the synthetic ``_id`` column.

    CKAN's ``numeric`` is exact, and is read as ``float64`` only where every
    value reads back unchanged. A value that would be rounded fails the
    read, naming the column, rather than becoming a different number.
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
        # Undeclared numeric columns are read as text, then checked into
        # float64, so that no value is rounded on the way.
        self._numeric = tuple(
            name
            for name, kind in fields
            if kind.lower() == "numeric" and name not in explicit
        )
        text = dict.fromkeys(self._numeric, pa.string())
        self._csv = Csv(schema={**self._types, **text}, null_values=null_values)

    def read(self, path: Path) -> ReadResult:
        """Reads a verified dump and removes CKAN's synthetic identifier.

        Args:
            path: A stable local copy of the dump, supplied by the source.

        Returns:
            Typed business columns and resolved CSV interpretation details
            identifying the CKAN default reader.

        Raises:
            SourceError: If the shared CSV reader cannot parse the complete
                dump or a value does not fit its resolved type, including a
                ``numeric`` value that ``float64`` would round.
        """
        parsed = self._csv.read(path)
        table = parsed.table
        for name in self._numeric:
            index = table.schema.get_field_index(name)
            table = table.set_column(index, name, _float64(name, table[name]))
        if "_id" in table.column_names:
            table = table.drop_columns(["_id"])
        details = {**parsed.details, "reader": "ckan_datastore"}
        if self._numeric:
            # Record the types the table has, not the text read on the way.
            details["schema"] = json.dumps(
                {name: str(kind) for name, kind in self._types.items()},
                sort_keys=True,
            )
        return ReadResult(table=table, details=details)


def _float64(name: str, text: pa.ChunkedArray[Any]) -> pa.ChunkedArray[Any]:
    """Reads a numeric column as float64, refusing a value it would change.

    A value reads back unchanged when the shortest text of its float64 is the
    same number. Most values are that text already, such as ``12.5`` or a
    16-digit value a double printed, and a plain value of at most 15
    characters always reads back, such as ``12.50``. Only the rest are
    checked one by one.

    Raises:
        SourceError: If a value is not a number, or float64 would round it.
    """
    try:
        values = text.cast(pa.float64())
    except pa.ArrowInvalid as exc:
        raise SourceError(f"column {name!r}: {exc}") from exc
    # Arrow writes a float64 as the shortest text that reads back as it.
    unchanged = pc.equal(text, values.cast(pa.string()))
    plain = pc.and_(
        pc.less_equal(pc.binary_length(text), pa.scalar(15)),
        pc.invert(pc.match_substring(text, "e", ignore_case=True)),
    )
    others = pc.invert(pc.or_(unchanged, plain))
    for written, value in zip(
        pc.filter(text, others).to_pylist(),
        pc.filter(values, others).to_pylist(),
        strict=True,
    ):
        if written is None:  # a missing value cannot change
            continue
        exact = Decimal(written)
        if not exact.is_nan() and exact != Decimal(repr(value)):
            raise SourceError(
                f"column {name!r}: {written!r} would change if read as "
                "float64, the type for CKAN's numeric; declare the column's "
                "type in schema=: pa.float64() to accept the rounding, a "
                "pa.decimal128 with enough digits, or pa.string() to keep "
                "the text"
            )
    return values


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
