"""Arrow helpers shared by runtimes and export destinations."""

from __future__ import annotations

from typing import Any, cast

import pyarrow as pa


def take(table: pa.Table, indices: pa.Array[Any]) -> pa.Table:
    """Returns the rows of ``table`` at ``indices``, with its exact schema.

    pyarrow's own ``take`` has no kernel for view types (``string_view`` and
    ``binary_view``), which some Arrow producers emit, even inside lists and
    structs. Columns containing them are converted to the equivalent non-view
    type, taken, and converted back; other columns are taken directly.

    Args:
        table: The table to take rows from.
        indices: Row positions in ``table``.

    Returns:
        A table with the same schema, holding the rows at ``indices``.
    """
    columns = []
    for column in table.columns:
        plain = _without_views(column.type)
        if plain == column.type:
            columns.append(column.take(indices))
        else:
            columns.append(column.cast(plain).take(indices).cast(column.type))
    return pa.Table.from_arrays(columns, schema=table.schema)


def _without_views(arrow_type: pa.DataType) -> pa.DataType:
    t = arrow_type
    if pa.types.is_string_view(t):
        return pa.large_string()
    if pa.types.is_binary_view(t):
        return pa.large_binary()
    if pa.types.is_large_list(t) or pa.types.is_large_list_view(t):
        return pa.large_list(t.value_field.with_type(_without_views(t.value_type)))
    if pa.types.is_list(t) or pa.types.is_list_view(t):
        return pa.list_(t.value_field.with_type(_without_views(t.value_type)))
    if pa.types.is_fixed_size_list(t):
        field = t.value_field.with_type(_without_views(t.value_type))
        return cast(pa.DataType, pa.list_(field, t.list_size))
    if pa.types.is_struct(t):
        fields = [t.field(i) for i in range(t.num_fields)]
        return cast(
            pa.DataType,
            pa.struct([f.with_type(_without_views(f.type)) for f in fields]),
        )
    if pa.types.is_map(t):
        key, item = _without_views(t.key_type), _without_views(t.item_type)
        return cast(pa.DataType, pa.map_(key, item))
    if pa.types.is_dictionary(t):
        value_type = _without_views(t.value_type)
        # pyarrow-stubs type dictionary() with overloads that only accept
        # concrete, literal type parameters, which a generic rewrite cannot give.
        dictionary = pa.dictionary(t.index_type, value_type, t.ordered)  # type: ignore[call-overload]
        return cast(pa.DataType, dictionary)
    return t
