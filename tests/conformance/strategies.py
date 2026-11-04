"""Hypothesis strategies for generated tables and IR metrics.

Values are drawn from small pools so that equal values, duplicates, and
nulls are common, which is where engines tend to disagree.
"""

import math
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pyarrow as pa
from hypothesis import assume
from hypothesis import strategies as st

from quollara.core import ir, typecheck
from quollara.core.errors import IRTypeError

DICTIONARY = pa.dictionary(pa.int32(), pa.string())
TORONTO = ZoneInfo("America/Toronto")

_finite_floats = st.sampled_from([0.0, -0.0, 1.0, 1.5]) | st.floats(-1e6, 1e6)
_decimals = st.decimals(min_value=-5, max_value=5, places=2)
_strings = st.sampled_from(
    [
        *["A", "B", "é", "A\n", "\r", "\u2028", "\x1f", "²", "\u0661", "m²", "A\u0301"],
        # Text that is, or nearly is, a date, for the date format checks.
        *["2020-01-02", "02/01/2020", "2020-13-01", "20200229"],
    ]
) | st.text(max_size=2)
_dates = st.dates(min_value=date(2020, 1, 1), max_value=date(2020, 1, 5))
_times = st.sampled_from([time(0), time(12), time(23, 59)]) | st.times()
_durations = st.sampled_from(
    [timedelta(0), timedelta(days=1), timedelta(hours=-5), timedelta(microseconds=1500)]
)
# A value half a millisecond after another, as millisecond columns truncate it.
_naive_datetimes = st.sampled_from(
    [datetime(2020, 1, 1), datetime(2020, 1, 1, 0, 0, 0, 500)]
) | st.datetimes(min_value=datetime(2020, 1, 1), max_value=datetime(2020, 1, 3))
_aware_datetimes = st.datetimes(
    min_value=datetime(2020, 1, 1),
    max_value=datetime(2020, 1, 3),
    timezones=st.sampled_from([TORONTO, UTC]),
    allow_imaginary=False,
)


def _milliseconds[T: (datetime, timedelta)](value: T) -> T:
    """Truncates a value to whole milliseconds, as a millisecond column holds."""
    if isinstance(value, timedelta):
        return timedelta(milliseconds=value // timedelta(milliseconds=1))
    return value.replace(microsecond=value.microsecond // 1000 * 1000)


# One column per type family, with every string encoding and an untyped column.
# Millisecond columns compare with microsecond literals.
COLUMNS: dict[str, tuple[pa.DataType, st.SearchStrategy[Any]]] = {
    "bool": (pa.bool_(), st.booleans()),
    "int": (pa.int64(), st.integers(-3, 3)),
    "float": (pa.float64(), _finite_floats | st.just(math.nan)),  # NaN is a value
    "float32": (pa.float32(), _finite_floats | st.just(math.nan)),
    "decimal": (pa.decimal128(5, 2), _decimals),
    "str": (pa.string(), _strings),
    "large_str": (pa.large_string(), _strings),
    "str_view": (pa.string_view(), _strings),
    "dict_str": (DICTIONARY, st.sampled_from(["A", "B"])),
    "date": (pa.date32(), _dates),
    "time": (pa.time64("us"), _times),
    "duration": (pa.duration("us"), _durations),
    "duration_ms": (pa.duration("ms"), _durations.map(_milliseconds)),
    "ts_tz": (pa.timestamp("us", tz="America/Toronto"), _aware_datetimes),
    "ts": (pa.timestamp("us"), _naive_datetimes),
    "ts_ms": (pa.timestamp("ms"), _naive_datetimes.map(_milliseconds)),
    "untyped": (pa.null(), st.nothing()),
}
BOOLEAN_COLUMNS = ["bool", "untyped"]
STRING_COLUMNS = ["str", "large_str", "str_view", "dict_str"]
PATTERNS = [
    "^A",
    "A$",
    "^$",
    "B",
    "[Aa]",
    "[0-9]",
    "^.{2}$",
    "[AB]",
    "^(A|B)$",
    "é",
    "^[A-Za-z0-9_]+$",
    ".",
    "(?m)^A$",
    "(?s)^.$",
    "^A{0,2}$",
]

# Groups of columns whose values compare with each other, with literals that
# compare with them. Untyped columns compare with every group.
GROUPS: list[tuple[list[str], st.SearchStrategy[Any]]] = [
    (["int"], st.integers(-3, 3)),
    (["float", "float32"], _finite_floats),
    (["decimal"], _decimals),
    (["str", "large_str", "str_view", "dict_str"], _strings),
    (["bool"], st.booleans()),
    (["date"], _dates),
    (["time"], _times),
    (["duration", "duration_ms"], _durations),
    (["ts_tz"], _aware_datetimes),
    (["ts", "ts_ms"], _naive_datetimes),
]

# Every cross-family pair has its own strategy so targeted tests can exercise
# all six conversions. Decimal-column floats stay within its precision/scale.
CROSS_FAMILY_LITERALS: dict[tuple[str, str], st.SearchStrategy[Any]] = {
    ("int", "float"): st.integers(-3, 3).map(float),
    ("int", "decimal"): st.integers(-3, 3).map(Decimal),
    ("float", "int"): st.integers(-3, 3)
    | st.sampled_from([-(2**53), 2**53, 2**53 + 2]),
    ("float", "decimal"): st.integers(-12, 12).map(lambda n: Decimal(n) / 4),
    ("float32", "int"): st.integers(-3, 3) | st.sampled_from([2**24 + 1, 2**53]),
    ("float32", "decimal"): st.integers(-12, 12).map(lambda n: Decimal(n) / 4),
    ("decimal", "int"): st.integers(-3, 3),
    ("decimal", "float"): _decimals.map(float),
}


@st.composite
def tables(draw: st.DrawFn, columns: Sequence[str] = tuple(COLUMNS)) -> pa.Table:
    """Tables of 0 to 6 rows with random nulls, split into random batches.

    Args:
        draw: Hypothesis's draw function.
        columns: The columns of ``COLUMNS`` to draw; all of them by default.

    Returns:
        A table holding the given columns, in that order.
    """
    rows = draw(st.integers(0, 6))
    arrays: dict[str, pa.Array[Any]] = {}
    for name in columns:
        arrow_type, values = COLUMNS[name]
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


@st.composite
def comparisons(draw: st.DrawFn) -> ir.Expr:
    """A comparison between comparable columns, or a column and a literal."""
    columns, literals = draw(st.sampled_from(GROUPS))
    candidates = [*columns, "untyped"]
    left = ir.col(draw(st.sampled_from(candidates)))
    right = draw(st.sampled_from(candidates).map(ir.col) | literals.map(ir.lit))
    return ir.Compare(draw(st.sampled_from(list(ir.CompareOp))), left, right)


@st.composite
def memberships(draw: st.DrawFn) -> ir.Expr:
    """An is_in over a literal set, or a between over literal bounds."""
    columns, literals = draw(st.sampled_from(GROUPS))
    operand = ir.col(draw(st.sampled_from([*columns, "untyped"])))
    if draw(st.booleans()):
        return operand.is_in(draw(st.lists(literals, max_size=3)))
    low, high = sorted(draw(st.lists(literals, min_size=2, max_size=2)))
    return operand.between(low, high)


@st.composite
def cross_family_predicates(
    draw: st.DrawFn, pair: tuple[str, str] | None = None
) -> ir.Expr:
    """Comparisons, bounds, and memberships whose literals can be read exactly.

    Args:
        draw: Hypothesis's draw function.
        pair: Optional column/literal families to exercise a specific conversion.

    Returns:
        A predicate comparing a numeric column with another family's literals.
    """
    if pair is None:
        pair = draw(st.sampled_from(list(CROSS_FAMILY_LITERALS)))
    operand = ir.col(pair[0])
    literals = CROSS_FAMILY_LITERALS[pair]
    kind = draw(st.sampled_from(["compare", "between", "is_in"]))
    if kind == "is_in":
        return operand.is_in(draw(st.lists(literals, min_size=1, max_size=3)))
    if kind == "between":
        low, high = sorted(draw(st.lists(literals, min_size=2, max_size=2)))
        return operand.between(low, high)
    left: ir.Expr = operand
    right: ir.Expr = ir.lit(draw(literals))
    if draw(st.booleans()):
        left, right = right, left
    return ir.Compare(draw(st.sampled_from(list(ir.CompareOp))), left, right)


@st.composite
def string_predicates(draw: st.DrawFn) -> ir.Expr:
    """A regex match, or a comparison of a string's length."""
    column = ir.col(draw(st.sampled_from([*STRING_COLUMNS, "untyped"])))
    if draw(st.booleans()):
        return column.matches(draw(st.sampled_from(PATTERNS)))
    op = draw(st.sampled_from(list(ir.CompareOp)))
    return ir.Compare(op, column.str_len(), ir.lit(draw(st.integers(0, 3))))


@st.composite
def near_predicates(draw: st.DrawFn) -> ir.Expr:
    """Floats, or sums of them, near others up to rounding and a tolerance."""
    left: ir.Expr = ir.col(draw(st.sampled_from(["float", "float32"])))
    right = draw(
        st.sampled_from(["float", "float32"]).map(ir.col) | _finite_floats.map(ir.lit)
    )
    within = draw(st.sampled_from([None, 0, 1e-9, 0.005, 1.0]))
    if draw(st.booleans()):
        left = left + ir.col(draw(st.sampled_from(["float", "float32"])))
    return left.near(right, within=within)


NUMERIC_COLUMNS = ["int", "float", "float32", "decimal"]


_ARITHMETIC_LITERALS: st.SearchStrategy[ir.LiteralValue] = st.sampled_from(
    [0, 1, -2, 2**53 + 1, 2**62, 0.5, -0.0, Decimal("1.50"), Decimal("0.01")]
)


@st.composite
def arithmetic_expressions(draw: st.DrawFn) -> ir.Expr:
    """Arithmetic over the numeric columns and literals, well typed.

    Trees the type rules refuse, such as a decimal with a float, are drawn
    again, so every case reaches the runtime.
    """
    leaves = st.sampled_from(NUMERIC_COLUMNS).map(ir.col) | _ARITHMETIC_LITERALS.map(
        ir.lit
    )
    tree = draw(
        st.recursive(
            leaves,
            lambda inner: st.one_of(
                st.tuples(inner, inner).map(lambda p: p[0] + p[1]),
                st.tuples(inner, inner).map(lambda p: p[0] - p[1]),
                st.tuples(inner, inner).map(lambda p: p[0] * p[1]),
                st.tuples(inner, inner).map(lambda p: p[0] / p[1]),
                inner.map(lambda e: -e),
                inner.map(abs),
            ),
            max_leaves=4,
        )
    )
    if not isinstance(tree, ir.ARITHMETIC):
        tree = tree + 0 if not isinstance(tree, ir.Lit) else ir.col("int") + tree
    schema = pa.schema([(name, COLUMNS[name][0]) for name in NUMERIC_COLUMNS])
    try:
        typecheck.check(tree, schema)
    except IRTypeError:
        assume(False)
    return tree


@st.composite
def duplicates(draw: st.DrawFn) -> ir.Expr:
    """Duplicate detection over one or two columns of any family."""
    names = draw(st.lists(st.sampled_from(list(COLUMNS)), min_size=1, max_size=2))
    return ir.is_duplicated(*(ir.col(name) for name in names))


def _combined(leaves: st.SearchStrategy[ir.Expr]) -> st.SearchStrategy[ir.Expr]:
    return st.recursive(
        leaves,
        lambda inner: st.one_of(
            inner.map(lambda e: ~e),
            inner.map(lambda e: e.is_null()),
            st.tuples(inner, inner).map(lambda pair: pair[0] & pair[1]),
            st.tuples(inner, inner).map(lambda pair: pair[0] | pair[1]),
        ),
        max_leaves=5,
    )


_row_leaves = st.one_of(
    st.sampled_from(list(COLUMNS)).map(lambda name: ir.col(name).is_null()),
    st.sampled_from(BOOLEAN_COLUMNS).map(ir.col),
    comparisons(),
    memberships(),
    cross_family_predicates(),
    string_predicates(),
    near_predicates(),
)
row_predicates: st.SearchStrategy[ir.Expr] = _combined(_row_leaves)
"""Well-typed boolean expressions that decide each row from that row alone."""

predicates: st.SearchStrategy[ir.Expr] = _combined(st.one_of(_row_leaves, duplicates()))
"""Well-typed boolean expressions over the generated columns."""

aggregations: st.SearchStrategy[ir.Agg] = st.one_of(
    st.just(ir.row_count()),
    st.sampled_from(list(COLUMNS)).map(lambda name: ir.count(ir.col(name))),
    predicates.map(ir.count),
    predicates.map(ir.count_where),
    st.sampled_from(list(COLUMNS)).map(lambda name: ir.n_unique(ir.col(name))),
    st.sampled_from(list(COLUMNS)).map(lambda name: ir.minimum(ir.col(name))),
    st.sampled_from(list(COLUMNS)).map(lambda name: ir.maximum(ir.col(name))),
    st.sampled_from([*NUMERIC_COLUMNS, "untyped"]).map(
        lambda name: ir.mean(ir.col(name))
    ),
    st.sampled_from(NUMERIC_COLUMNS).map(
        lambda name: ir.mean(ir.col(name) + ir.col(name))
    ),
)
"""Well-typed aggregations over the generated columns."""


@st.composite
def mean_tables(draw: st.DrawFn) -> pa.Table:
    """Small chunked tables spanning the storage range of every numeric family."""
    families: list[tuple[pa.DataType, st.SearchStrategy[Any]]] = [
        (pa.float32(), st.floats(width=32)),
        (pa.float64(), st.floats(width=64)),
        (pa.int64(), st.integers(-(2**63), 2**63 - 1)),
        (
            pa.decimal128(38, 10),
            st.decimals(
                min_value=Decimal("-9999999999999999999999999999.9999999999"),
                max_value=Decimal("9999999999999999999999999999.9999999999"),
                places=10,
            ),
        ),
    ]
    dtype, values = draw(st.sampled_from(families))
    data = draw(st.lists(st.none() | values, max_size=20))
    table = pa.table({"x": pa.array(data, dtype)})
    chunk_size = draw(st.integers(1, max(len(data), 1)))
    return pa.Table.from_batches(
        table.to_batches(max_chunksize=chunk_size), schema=table.schema
    )


@st.composite
def incomparable(draw: st.DrawFn) -> ir.Expr:
    """A comparison between two groups whose values do not compare."""
    first, second = draw(
        st.lists(st.sampled_from(GROUPS), min_size=2, max_size=2, unique_by=id)
    )
    left = ir.col(draw(st.sampled_from(first[0])))
    # Number literals may be read as the left column's family. Two numeric
    # columns of different families are always incomparable.
    numeric_pair = first[0][0] in NUMERIC_COLUMNS and second[0][0] in NUMERIC_COLUMNS
    rights = st.sampled_from(second[0]).map(ir.col)
    if not numeric_pair:
        rights |= second[1].map(ir.lit)
    right = draw(rights)
    return ir.Compare(draw(st.sampled_from(list(ir.CompareOp))), left, right)
