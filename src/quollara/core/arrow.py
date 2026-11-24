"""Arrow helpers shared by core, runtimes, and failing-row capture."""

# Code that builds an Arrow type from a type known only at run time belongs
# here, and gives pyarrow concrete values: its type stubs make parametric
# types generic, such as a fixed-size list over its size, and a type read
# from a schema leaves those parameters unknown to the type checker.

from __future__ import annotations

from collections.abc import Collection
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc


def take(table: pa.Table, indices: pa.Array[Any]) -> pa.Table:
    """Returns the rows of ``table`` at ``indices``, with its exact schema.

    Any column type works, including view types such as ``string_view``,
    and types pyarrow has no ``take`` for, such as run-end encoded values.

    Args:
        table: The table to take rows from.
        indices: Row positions in ``table``.

    Returns:
        A table with the same schema, holding the rows at ``indices``; one
        row per index even if the table has no columns.
    """
    if table.num_columns == 0:
        return without_columns(len(indices), table.schema.metadata)
    columns = []
    for column in table.columns:
        # pyarrow cannot take view types, so they are taken as their plain
        # equivalents and converted back.
        plain = _without_views(column.type)
        try:
            if plain == column.type:
                columns.append(column.take(indices))
            else:
                columns.append(column.cast(plain).take(indices).cast(column.type))
        except pa.ArrowNotImplementedError:
            # Some types have no take at all, such as run-end encoded values,
            # alone or inside a struct. Slicing works for every type, a row
            # at a time.
            columns.append(_sliced(column, indices))
    return pa.Table.from_arrays(columns, schema=table.schema)


def without_columns(
    num_rows: int, metadata: dict[bytes, bytes] | None = None
) -> pa.Table:
    """Returns a table with no columns and ``num_rows`` rows.

    pyarrow counts a table's rows from its columns, so a table built from no
    columns, or taken from one with none, otherwise has no rows.

    Args:
        num_rows: How many rows the table has.
        metadata: The schema's metadata, or None for none.

    Returns:
        A table with no columns, ``num_rows`` rows, and ``metadata``.
    """
    # Dropping a table's last column keeps its rows.
    table = pa.table({"rows": pa.nulls(num_rows)}, metadata=metadata)
    return table.drop_columns(["rows"])


def with_metadata(table: pa.Table, metadata: dict[bytes, bytes] | None) -> pa.Table:
    """Returns ``table`` with its schema's metadata replaced, and every row.

    ``Table.replace_schema_metadata`` drops the rows of a table with no
    columns; this keeps them.

    Args:
        table: The table.
        metadata: The new metadata, or None for none.

    Returns:
        The same columns and rows, with ``metadata``.
    """
    if table.num_columns:
        return table.replace_schema_metadata(metadata)
    return without_columns(table.num_rows, metadata)


def value_type(arrow_type: pa.DataType) -> pa.DataType:
    """Returns the type of a column's values, looking through their encoding.

    Args:
        arrow_type: A column's type.

    Returns:
        The value type of a dictionary-encoded or run-end encoded type,
        otherwise the type itself.
    """
    while pa.types.is_dictionary(arrow_type) or pa.types.is_run_end_encoded(arrow_type):
        arrow_type = arrow_type.value_type
    return arrow_type


def is_list(arrow_type: pa.DataType) -> bool:
    """Reports whether a type is an ordered list, including Arrow list views.

    Args:
        arrow_type: A logical value type, without dictionary encoding.

    Returns:
        True for variable, large, fixed-size and view lists; false for maps.
    """
    return any(
        matches(arrow_type)
        for matches in (
            pa.types.is_list,
            pa.types.is_large_list,
            pa.types.is_fixed_size_list,
            pa.types.is_list_view,
            pa.types.is_large_list_view,
        )
    )


def decoded(column: pa.ChunkedArray[Any]) -> pa.ChunkedArray[Any]:
    """Returns a column's values one per row, decoding run-end encoding.

    Args:
        column: A column of any type.

    Returns:
        The decoded values of a run-end encoded column, otherwise the column
        itself.
    """
    if not pa.types.is_run_end_encoded(column.type):
        return column
    # pyarrow's type stubs leave out run_end_decode, so it is called by name.
    chunks = [pc.call_function("run_end_decode", [c]) for c in column.chunks]
    return pa.chunked_array(chunks, type=column.type.value_type)


def in_utc(arrow_type: pa.DataType) -> pa.DataType:
    """Returns a zoned timestamp type labeled UTC; other types as they are.

    A zoned timestamp stores instants in UTC, so the relabeled column holds
    the same values.
    """
    if pa.types.is_timestamp(arrow_type) and arrow_type.tz is not None:
        return pa.timestamp(arrow_type.unit, "UTC")
    return arrow_type


def as_decimal128(arrow_type: pa.DataType) -> pa.DataType:
    """Returns a ``decimal256`` of up to 38 digits as the same ``decimal128``.

    Other types, wider decimals included, are returned as they are.
    """
    if pa.types.is_decimal256(arrow_type) and arrow_type.precision <= 38:
        return pa.decimal128(arrow_type.precision, arrow_type.scale)
    return arrow_type


def decimal_type(value: Decimal) -> pa.DataType | None:
    """Returns the decimal128 type that holds a decimal exactly, as written.

    The precision counts every digit written around the point, and the
    scale the digits after it: ``Decimal("12.50")`` is ``decimal128(4, 2)``.

    Args:
        value: The decimal.

    Returns:
        The type, or None if no decimal128 holds the value: it needs more
        than 38 digits, or is not finite.
    """
    _, digits, exponent = value.as_tuple()
    if not isinstance(exponent, int):  # NaN and infinities have no digits
        return None
    scale = max(-exponent, 0)
    precision = max(len(digits) + max(exponent, 0), scale)
    return pa.decimal128(precision, scale) if precision <= 38 else None


def unused_name(name: str, taken: Collection[str]) -> str:
    """Returns ``name``, with leading underscores added until it is not taken.

    Args:
        name: The name wanted, such as a helper column's.
        taken: The names already in use, such as a table's columns.
    """
    while name in taken:
        name = f"_{name}"
    return name


def _sliced(
    column: pa.ChunkedArray[Any], indices: pa.Array[Any]
) -> pa.ChunkedArray[Any]:
    rows: list[pa.Array[Any]] = []
    for index in indices.to_pylist():
        if index is not None:  # never null: every position is a row
            rows.extend(column.slice(index, 1).chunks)
    taken = [pa.concat_arrays(rows)] if rows else []
    return pa.chunked_array(taken, type=column.type)


def _without_views(t: pa.DataType) -> pa.DataType:
    # take has no kernel for string_view and binary_view, nor for lists,
    # structs, and maps whose values hold them. Dictionaries and list views
    # are taken by their indices or offsets alone, so they stay as they are.
    if pa.types.is_string_view(t):
        return pa.large_string()
    if pa.types.is_binary_view(t):
        return pa.large_binary()
    if pa.types.is_large_list(t):
        return pa.large_list(t.value_field.with_type(_without_views(t.value_type)))
    if pa.types.is_list(t):
        return pa.list_(t.value_field.with_type(_without_views(t.value_type)))
    if pa.types.is_fixed_size_list(t):
        field = t.value_field.with_type(_without_views(t.value_type))
        return pa.list_(field, int(t.list_size))
    if pa.types.is_struct(t):
        return pa.struct([f.with_type(_without_views(f.type)) for f in t.fields])
    if pa.types.is_map(t):
        return pa.map_(_without_views(t.key_type), _without_views(t.item_type))
    return t


UNSUPPORTED = b"quollara:unsupported"
"""Field metadata marking a column Quollara cannot read exactly, with why.

Its value is the reason. The column holds a placeholder type, and is never
compared, computed or transferred as if it held that type.
"""

ENGINE_TYPE = b"quollara:engine_type"
"""Field metadata naming an unsupported column's type in its engine."""


def unsupported(
    name: str,
    engine_type: str,
    reason: str,
    *,
    nullable: bool = True,
    placeholder: pa.DataType | None = None,
) -> pa.Field[pa.DataType]:
    """Returns a field for a column Quollara cannot read exactly.

    Args:
        name: The column's name.
        engine_type: Its type as the engine names it, such as ``int4[]``.
        reason: Why Quollara cannot read it, as errors say it.
        nullable: Whether it can hold missing values.
        placeholder: The type the field holds in its place; text by default.
    """
    metadata = {UNSUPPORTED: reason.encode(), ENGINE_TYPE: engine_type.encode()}
    return pa.field(name, placeholder or pa.string(), nullable, metadata)


def is_readable(field: pa.Field[pa.DataType]) -> bool:
    """Reports whether Quollara reads a field exactly, nested fields included."""
    if field.metadata and UNSUPPORTED in field.metadata:
        return False
    return all(is_readable(child) for child in _children(field.type))


def unreadable_reason(field: pa.Field[pa.DataType]) -> str | None:
    """Returns why Quollara cannot read a field, or None if it can."""
    if field.metadata and UNSUPPORTED in field.metadata:
        return field.metadata[UNSUPPORTED].decode()
    reasons = [r for child in _children(field.type) if (r := unreadable_reason(child))]
    return "; ".join(reasons) or None


def _children(arrow_type: pa.DataType) -> list[pa.Field[pa.DataType]]:
    arrow_type = value_type(arrow_type)
    if pa.types.is_struct(arrow_type):
        return list(arrow_type.fields)
    if is_list(arrow_type):
        # Every list type has one; is_list does not narrow the type.
        listed: Any = arrow_type
        return [listed.value_field]
    if pa.types.is_map(arrow_type):
        return [arrow_type.key_field, arrow_type.item_field]
    return []


def is_json(arrow_type: pa.DataType) -> bool:
    """Reports whether a type is JSON text: Arrow's ``arrow.json`` type."""
    return isinstance(value_type(arrow_type), pa.JsonType)


def type_name(arrow_type: pa.DataType) -> str:
    """Names a type as messages and records say it: Arrow's name, JSON as json."""
    return str(arrow_type).replace("extension<arrow.json>", "json")


def field_type_name(field: pa.Field[pa.DataType]) -> str:
    """Names a column's type as messages and records say it.

    A column Quollara cannot read is named ``unsupported: `` and its type in
    its engine, such as ``unsupported: int4[]``.
    """
    if is_readable(field):
        return type_name(field.type)
    metadata = field.metadata or {}
    engine = metadata.get(ENGINE_TYPE)
    return f"unsupported: {engine.decode() if engine else type_name(field.type)}"


def readable(schema: pa.Schema) -> list[pa.Field[pa.DataType]]:
    """Returns the fields Quollara reads exactly, in order: those it can send."""
    return [field for field in schema if is_readable(field)]
