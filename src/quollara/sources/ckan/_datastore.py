"""CKAN datastore interpretation, composed from the shared CSV reader."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from quollara.core.format import ReadResult
from quollara.formats import Csv


class CkanDatastore:
    """Reads a CKAN datastore dump with the types the portal declares.

    It reads the dump as CSV, applies CKAN's types, and drops CKAN's own
    ``_id`` column. A ``numeric`` column is read as ``float64`` only if no
    value changes; otherwise it is read as text, and recorded as unreadable
    with why, never quoting the value, which is logged. It contacts nothing:
    the source supplies the declared fields and the dump.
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
            identifying the CKAN default reader. A column with a value that
            does not fit its type, including a ``numeric`` value that
            ``float64`` would round, is text, and is in
            ``unreadable_columns`` with why.

        Raises:
            SourceError: If the shared CSV reader cannot parse the complete
                dump.
        """
        parsed = self._csv.read(path)
        table = parsed.table
        unreadable = dict(parsed.unreadable_columns)
        for name in self._numeric:
            index = table.schema.get_field_index(name)
            try:
                table = table.set_column(index, name, _float64(table[name]))
            except ValueError as exc:
                # The error it was raised from names the value; only the log
                # has it.
                _logger.warning(
                    "Column %r could not be read as declared", name, exc_info=exc
                )
                unreadable[name] = str(exc)
        if "_id" in table.column_names:
            table = table.drop_columns(["_id"])
        details = {**parsed.details, "reader": "ckan_datastore"}
        if self._numeric:
            # Record the types the table has, not the text read on the way.
            types = {**self._types, **dict.fromkeys(unreadable, pa.string())}
            details["schema"] = json.dumps(
                {name: str(kind) for name, kind in types.items()}, sort_keys=True
            )
        return ReadResult(table, details, unreadable)


_logger = logging.getLogger(__name__)


def _float64(text: pa.ChunkedArray[Any]) -> pa.ChunkedArray[Any]:
    """Reads a numeric column as float64, refusing a value it would change.

    Raises:
        ValueError: If a value is not a number, or float64 would round it.
            Its message never quotes the value; the error it is raised from
            does.
    """
    try:
        values = text.cast(pa.float64())
    except pa.ArrowInvalid as exc:
        raise ValueError(
            "a value is not a number, so the column was read as text; if it "
            "marks a missing value, list it in null_values="
        ) from exc
    # A value is unchanged when its float64's shortest text, which Arrow
    # writes, is the same number. Most values are that text already, and a
    # plain value of at most 15 characters, such as 12.50, always reads back;
    # only the rest are checked one by one.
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
            raise ValueError(
                "a value would change if read as float64, the type for CKAN's "
                "numeric, so the column was read as text; declare its type in "
                "schema=: pa.float64() to accept the rounding, a pa.decimal128 "
                "with enough digits, or pa.string() to keep the text"
            ) from ValueError(f"{written!r} would change if read as float64")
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
