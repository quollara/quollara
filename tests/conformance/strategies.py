"""Hypothesis strategies for generated tables and IR metrics."""

from typing import Any

import pyarrow as pa
from hypothesis import strategies as st

from quollara.core import ir

DICTIONARY = pa.dictionary(pa.int32(), pa.string())

# One column per type family, with every string encoding and an untyped column.
COLUMNS: dict[str, tuple[pa.DataType, st.SearchStrategy[object]]] = {
    "bool": (pa.bool_(), st.booleans()),
    "int": (pa.int64(), st.integers(-3, 3)),
    "float": (pa.float64(), st.floats(allow_infinity=False)),  # NaN is a value
    "str": (pa.string(), st.text(max_size=2)),
    "large_str": (pa.large_string(), st.text(max_size=2)),
    "str_view": (pa.string_view(), st.text(max_size=2)),
    "dict_str": (DICTIONARY, st.sampled_from(["A", "B"])),
    "date": (pa.date32(), st.dates()),
    "untyped": (pa.null(), st.nothing()),
}
BOOLEAN_COLUMNS = ["bool", "untyped"]
NON_BOOLEAN_COLUMNS = [
    name for name in COLUMNS if name not in BOOLEAN_COLUMNS and name != "untyped"
]


@st.composite
def tables(draw: st.DrawFn) -> pa.Table:
    """Tables of 0 to 6 rows with random nulls, split into random batches."""
    rows = draw(st.integers(0, 6))
    arrays: dict[str, pa.Array[Any]] = {}
    for name, (arrow_type, values) in COLUMNS.items():
        data = draw(st.lists(st.none() | values, min_size=rows, max_size=rows))
        if arrow_type == DICTIONARY:
            arrays[name] = pa.array(data, pa.string()).dictionary_encode()
        else:
            arrays[name] = pa.array(data, arrow_type)
    table = pa.table(arrays)
    batch_size = draw(st.integers(1, max(rows, 1)))
    return pa.Table.from_batches(
        table.to_batches(max_chunksize=batch_size), schema=table.schema
    )


_leaves = st.one_of(
    st.sampled_from(list(COLUMNS)).map(lambda name: ir.col(name).is_null()),
    st.sampled_from(BOOLEAN_COLUMNS).map(ir.col),
)
predicates: st.SearchStrategy[ir.Expr] = st.recursive(
    _leaves,
    lambda inner: st.one_of(
        inner.map(lambda e: ~e),
        inner.map(lambda e: e.is_null()),
        st.tuples(inner, inner).map(lambda pair: pair[0] & pair[1]),
        st.tuples(inner, inner).map(lambda pair: pair[0] | pair[1]),
    ),
    max_leaves=5,
)
"""Well-typed boolean expressions over the generated columns."""

aggregations: st.SearchStrategy[ir.Agg] = st.one_of(
    st.just(ir.row_count()),
    st.sampled_from(list(COLUMNS)).map(lambda name: ir.count(ir.col(name))),
    predicates.map(ir.count),
    predicates.map(ir.count_where),
)
"""Well-typed aggregations over the generated columns."""


@st.composite
def ill_typed_aggregations(draw: st.DrawFn) -> ir.Agg:
    """Aggregations with a non-boolean column in a boolean position."""
    bad = ir.col(draw(st.sampled_from(NON_BOOLEAN_COLUMNS)))
    other = draw(predicates)
    predicate = draw(st.sampled_from([bad, ~bad, bad & other, other | bad]))
    return ir.count_where(predicate)
