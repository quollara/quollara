"""The engine contract: an engine computes what Polars does, in few queries.

The shared suite runs each case on its own table, which in a billed or
remote engine costs a load and a query each. Here every case for one table
is one plan: the table is loaded once, and the engine computes every key in
one query (and failing rows in one more). Each key is compared with what the
Polars runtime, which the shared suite holds to every expected value,
computes on the same rows: the same value, or an error on both.

An engine runs these tests instead of the shared suite when each query
costs money or time: BigQuery, PostgreSQL, MySQL and Snowflake.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest
from support.bigquery import bigquery_dataset as bigquery_dataset
from support.bigquery import bigquery_loader, bigquery_storage
from support.mysql import held_by_mysql, mysql_loader, mysql_storage
from support.mysql import mysql_url as mysql_url
from support.postgres import postgres_conninfo as postgres_conninfo
from support.postgres import postgres_loader, postgres_storage, without_nul
from support.runtime import NativeRuntime, compute
from support.snowflake import snowflake_connect as snowflake_connect
from support.snowflake import snowflake_loader, snowflake_storage

from quollara.core import ir
from quollara.core.dataset import SnapshotDataset
from quollara.core.reference import evaluate
from quollara.core.runtime import Plan
from quollara.runtimes.bigquery import BigQueryRuntime
from quollara.runtimes.mysql import MySQLRuntime
from quollara.runtimes.polars import PolarsRuntime
from quollara.runtimes.postgres import PostgreSQLRuntime
from quollara.runtimes.snowflake import SnowflakeRuntime

from . import test_aggregations
from .values import same, same_rows, within_mean_accuracy

ENGINES = [
    pytest.param("postgres", marks=[pytest.mark.postgres, pytest.mark.live]),
    pytest.param("bigquery", marks=[pytest.mark.bigquery, pytest.mark.live]),
    pytest.param("mysql", marks=[pytest.mark.mysql, pytest.mark.live]),
    pytest.param("snowflake", marks=[pytest.mark.snowflake, pytest.mark.live]),
]


@dataclass(frozen=True)
class Known:
    """Where an engine reports an error instead of Polars' value, and why.

    Attributes:
        cases: A pattern of the case IDs it applies to.
        error: Words the engine's error has.
        reason: Why the engine cannot give the value.
    """

    cases: str
    error: str
    reason: str


# Where an engine is known to differ, by engine. Strict: every difference
# must be one of these, with its error, and each must still differ where it
# applies, so a fix fails the run until its entry is removed.
KNOWN: dict[str, tuple[Known, ...]] = {
    "mysql": (
        Known(
            r"(float|extreme):(add|sub|mul|div)\b",
            "MySQL reported 1690",
            "MySQL's floats hold no infinity: a result past the largest float "
            "is an error, where the IR's is infinite",
        ),
        Known(
            r"float:(between|eq_literal|in):|extreme:\w+:infinite:",
            "floats hold no NaN or infinity",
            "MySQL's floats hold no infinity: a check with an infinite literal "
            "is an error",
        ),
    ),
}


@pytest.fixture(params=ENGINES, scope="module")
def engine(request: pytest.FixtureRequest) -> NativeRuntime:
    match request.param:
        case "postgres":
            conninfo = request.getfixturevalue("postgres_conninfo")
            return NativeRuntime(
                PostgreSQLRuntime(),
                postgres_loader(conninfo),
                postgres_storage,
                narrow=without_nul,
            )
        case "mysql":
            url = request.getfixturevalue("mysql_url")
            return NativeRuntime(
                MySQLRuntime(),
                mysql_loader(url),
                mysql_storage,
                narrow=held_by_mysql,
            )
        case "snowflake":
            connect = request.getfixturevalue("snowflake_connect")
            return NativeRuntime(
                SnowflakeRuntime(),
                snowflake_loader(connect),
                snowflake_storage,
            )
        case "bigquery":
            client, dataset = request.getfixturevalue("bigquery_dataset")
            return NativeRuntime(
                BigQueryRuntime(), bigquery_loader(client, dataset), bigquery_storage
            )
    raise AssertionError(request.param)


@dataclass(frozen=True)
class Case:
    """One key of a table's plan: a metric, or a failing-row condition."""

    id: str
    metric: ir.Agg | None = None
    failing: ir.Expr | None = None
    scope: ir.Expr | None = None


@dataclass(frozen=True)
class Table:
    """A table and every case computed on it, in one plan."""

    name: str
    data: Callable[[], pa.Table]
    cases: tuple[Case, ...]
    failing_rows_limit: int | None = None
    where: ir.Expr | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)


def _snapshot(dataset: Callable[[], Any]) -> Callable[[], pa.Table]:
    def table() -> pa.Table:
        source = dataset()
        assert isinstance(source, SnapshotDataset)
        return source.snapshot().table

    return table


def _aggregation_tables() -> list[Table]:
    """The aggregation cases of the shared suite, by their table."""
    grouped: dict[str, tuple[Callable[[], Any], list[Case]]] = {}
    for param in [*test_aggregations.CASES, *test_aggregations.VALUE_CASES]:
        dataset, metric, _ = param.values
        name = dataset.__name__  # type: ignore[union-attr]
        _, cases = grouped.setdefault(name, (dataset, []))  # type: ignore[arg-type]
        cases.append(Case(f"{name}:{param.id}", metric=metric))  # type: ignore[arg-type]
    return [
        Table(f"aggregations:{name}", _snapshot(dataset), tuple(cases))
        for name, (dataset, cases) in grouped.items()
    ]


# One row per boundary: integer limits, NaN and infinities, decimals at their
# precision, text that collations would fold, dates at the calendar's edges.
def _wide() -> pa.Table:
    utc = UTC
    return pa.table(
        {
            "i": pa.array([0, 1, -1, 2**63 - 1, -(2**63), None, 7], pa.int64()),
            "j": pa.array([2, 0, 3, 1, -1, 5, None], pa.int64()),
            "f": pa.array(
                [1.5, math.nan, math.inf, -math.inf, -0.0, 1e308, None], pa.float64()
            ),
            "g": pa.array(
                [2.0, 1.0, math.nan, math.inf, 0.0, 1e308, 3.0], pa.float64()
            ),
            "d": pa.array(
                [
                    Decimal("1.25"),
                    Decimal("-3.00"),
                    Decimal("99999999.99"),
                    Decimal("0.00"),
                    None,
                    Decimal("2.50"),
                    Decimal("-0.01"),
                ],
                pa.decimal128(10, 2),
            ),
            "e": pa.array(
                [
                    Decimal("2.00"),
                    Decimal("1.00"),
                    Decimal("99999999.99"),
                    Decimal("0.00"),
                    Decimal("1.00"),
                    None,
                    Decimal("0.01"),
                ],
                pa.decimal128(10, 2),
            ),
            # Single precision: 16777217 is stored as 16777216.
            "h": pa.array(
                [16777216.0, 0.1, -1.5, None, 3.0e38, 2.5, 7.0], pa.float32()
            ),
            "s": pa.array(["A", "a", "é", "M5V 2T6 ", "", None, "Z"]),
            "t": pa.array(["a", "A", "e", "M5V 2T6", "", "x", None]),
            "b": pa.array([True, False, None, True, False, True, None]),
            "c": pa.array([False, False, True, None, True, True, None]),
            "day": pa.array(
                [
                    date(2026, 11, 12),
                    date(1, 1, 1),
                    date(9999, 12, 31),
                    None,
                    date(2024, 2, 29),
                    date(2026, 11, 12),
                    date(1970, 1, 1),
                ],
                pa.date32(),
            ),
            "ts": pa.array(
                [
                    datetime(2026, 11, 12, 5, 0, tzinfo=utc),
                    datetime(2026, 11, 12, 5, 0, 0, 1, tzinfo=utc),
                    None,
                    datetime(1970, 1, 1, tzinfo=utc),
                    datetime(2026, 1, 1, 23, 59, 59, 999999, tzinfo=utc),
                    datetime(2026, 11, 12, 5, 0, tzinfo=utc),
                    datetime(2000, 2, 29, 12, tzinfo=utc),
                ],
                pa.timestamp("us", "UTC"),
            ),
            "naive": pa.array(
                [
                    datetime(2026, 11, 12, 5, 0),
                    None,
                    datetime(1, 1, 1),
                    datetime(9999, 12, 31, 23, 59, 59, 999999),
                    datetime(2026, 11, 12, 5, 0),
                    datetime(2026, 11, 12),
                    datetime(1999, 12, 31, 23, 59),
                ],
                pa.timestamp("us"),
            ),
            "clock": pa.array(
                [
                    time(0),
                    time(23, 59, 59, 999999),
                    time(12),
                    None,
                    time(5, 41, 9),
                    time(12),
                    time(0, 0, 1),
                ],
                pa.time64("us"),
            ),
            "iso": pa.array(
                [
                    "2026-11-12",
                    "2026-02-30",
                    "0000-01-01",
                    "2026-1-1",
                    "20261112",
                    None,
                    "2024-02-29",
                ]
            ),
        }
    )


def _measured(name: str, node: ir.Expr, *, values: bool = True) -> list[Case]:
    """Cases that observe an expression: where it holds, is missing, fails.

    With ``values``, also its smallest and largest value, its distinct
    values, and its mean when it is a number.
    """
    cases = [
        Case(f"{name}:count", metric=ir.count(node)),
        Case(f"{name}:fails", metric=ir.count_where(ir.fails(node))),
    ]
    if values:
        cases += [
            Case(f"{name}:min", metric=ir.minimum(node)),
            Case(f"{name}:max", metric=ir.maximum(node)),
            Case(f"{name}:distinct", metric=ir.n_unique(node)),
        ]
    return cases


def _held(name: str, node: ir.Expr) -> list[Case]:
    """Cases for a condition: rows where it holds, is missing, fails."""
    return [
        Case(f"{name}:true", metric=ir.count_where(node)),
        Case(f"{name}:missing", metric=ir.count_where(node.is_null())),
        Case(f"{name}:fails", metric=ir.count_where(ir.fails(node))),
    ]


def _expression_cases() -> tuple[Case, ...]:
    c = ir.col
    cases: list[Case] = []
    pairs = [
        ("int", c("i"), c("j")),
        ("float", c("f"), c("g")),
        ("decimal", c("d"), c("e")),
        ("text", c("s"), c("t")),
        ("bool", c("b"), c("c")),
        ("int_float", c("i"), c("f")),
        ("int_decimal", c("i"), c("d")),
        ("decimal_float", c("d"), c("g")),
    ]
    for name, a, b in pairs:
        for op in ("eq", "ne", "lt", "le", "gt", "ge"):
            cases += _held(f"{name}:{op}", getattr(a, op)(b))
    literals: list[tuple[str, ir.Expr, Any, Any, list[Any]]] = [
        ("int", c("i"), -1, 7, [0, 7, 2**63 - 1]),
        ("float", c("f"), -1.0, math.inf, [1.5, math.inf, -0.0]),
        ("decimal", c("d"), Decimal("-3.00"), Decimal("2.50"), [Decimal("1.25")]),
        ("text", c("s"), "A", "a", ["a", "é", "M5V 2T6"]),
        ("day", c("day"), date(1970, 1, 1), date(2026, 11, 12), [date(1, 1, 1)]),
        (
            "ts",
            c("ts"),
            datetime(2026, 1, 1, tzinfo=UTC),
            datetime(2026, 11, 12, 5, tzinfo=UTC),
            [datetime(1970, 1, 1, tzinfo=UTC)],
        ),
        (
            "naive",
            c("naive"),
            datetime(1999, 1, 1),
            datetime(2026, 11, 12, 5),
            [datetime(1, 1, 1)],
        ),
        ("clock", c("clock"), time(0, 0, 1), time(12), [time(0), time(12)]),
    ]
    for name, column, low, high, members in literals:
        cases += _held(f"{name}:between", column.between(low, high))
        cases += _held(f"{name}:in", column.is_in(members))
        cases += _held(f"{name}:eq_literal", column.eq(high))
        cases += _measured(f"{name}:column", column)
    for op in ("eq", "ne", "lt", "gt"):
        cases += _held(f"float32:{op}_literal", getattr(c("h"), op)(16777217))
        cases += _held(f"float32_float:{op}", getattr(c("h"), op)(c("f")))
    cases += _measured("float32:column", c("h"))
    cases += _measured("float32:add", c("h") + c("h"))
    cases += _held("float32:near", c("h").near(0.1))
    # Extremes of a condition are booleans on every engine.
    cases += _measured("int:gt:extremes", c("i").gt(c("j")))
    cases += _held("float:is_nan_missing", ir.IsNull(c("f"), nan_is_missing=True))
    cases += _held("float:is_null", c("f").is_null())
    cases += _held("text:is_null", c("s").is_null())
    cases += _held("bool:not", ~c("b"))
    cases += _held("bool:and", c("b") & c("c"))
    cases += _held("bool:or", c("b") | c("c"))
    cases += _measured("bool:column", c("b"))
    for name, a, b in [
        ("int", c("i"), c("j")),
        ("float", c("f"), c("g")),
        ("decimal", c("d"), c("e")),
        ("int_float", c("i"), c("g")),
        ("int_decimal", c("j"), c("d")),
    ]:
        cases += _measured(f"{name}:add", a + b)
        cases += _measured(f"{name}:sub", a - b)
        cases += _measured(f"{name}:mul", a * b)
        cases += _measured(f"{name}:neg", -a)
        cases += _measured(f"{name}:abs", abs(a))
        if name != "decimal" and name != "int_decimal":
            cases += _measured(f"{name}:div", a / b)
    cases += [
        Case("float:mean", metric=ir.mean(c("g"))),
        Case("int:mean", metric=ir.mean(c("j"))),
        Case("decimal:mean", metric=ir.mean(c("d"))),
    ]
    cases += _measured("text:len", c("s").str_len())
    for layout in ("%Y-%m-%d", "%Y%m%d", "%Y-%m"):
        cases += _held(f"iso:{layout}", c("iso").is_valid_date(format=layout))
    cases += _measured("bool:count_true", ir.count_true(c("b"), c("c"), c("b")))
    cases += _held("text:duplicated", ir.is_duplicated(c("s")))
    cases += _held("day_ts:duplicated", ir.is_duplicated(c("day"), c("ts")))
    cases += _held("float:duplicated", ir.is_duplicated(c("g")))
    cases += _held("float:near", c("f").near(c("g"), within=0.5))
    cases += _held("float:near_exact", c("f").near(c("g")))
    cases += _held("int:near", c("i").near(c("j"), within=1))
    return tuple(cases)


def _texts() -> pa.Table:
    """Text where regex flavours differ: line ends, Unicode, metacharacters."""
    return pa.table(
        {
            "t": [
                "2026",
                "2026\n",
                "a\nb",
                "a\rb",
                "a\u2028b",
                "a\u0085b",
                "line1\nline2\n",
                "\n",
                "",
                "😀x",
                "é",
                "A.B",
                "a{2}",
                "back\\slash",
                "]-^&",
                "AbC",
                None,
            ]
        }
    )


_PATTERNS = [
    "^[0-9]{4}$",
    "[0-9]$",
    "^$",
    "(?m)^$",
    "(?m)^line2$",
    "(?m)[0-9]$",
    "a.b",
    "(?s)a.b",
    "a(?s:.)b",
    "^.$",
    "^(?s:.)$",
    r"\U0001F600",
    r"\u00e9",
    "^[^a]",
    r"\.",
    "A.B",
    r"a\{2\}",
    "a{x}",
    r"[\\]",
    "[]]",
    "[-]",
    "[&]",
    r"[\^]",
    "^(?P<y>[0-9]{2})+?$",
    "[a-c]{2,}",
    "bC|^A",
    "x*",
    r"\Ab",
    "(?m:^)l",
    r"\x41",
    "[\u2028]",
    "\r",
]


def _regex_cases() -> tuple[Case, ...]:
    return tuple(
        case
        for index, pattern in enumerate(_PATTERNS)
        for case in _held(f"regex:{index}:{pattern!r}", ir.col("t").matches(pattern))
    )


def _extremes() -> pa.Table:
    """Floats whose sums, products and quotients overflow or round to zero."""
    tiny = 5e-324
    return pa.table(
        {
            "a": [1e308, 1e-300, tiny, -1e308, 1.0, 1e308, 2.0**-600],
            "b": [1e-10, 1e300, 1e10, 1e-300, 3.0, -1e308, -(2.0**-600)],
        }
    )


def _extreme_cases() -> tuple[Case, ...]:
    a, b = ir.col("a"), ir.col("b")
    cases: list[Case] = []
    for name, node in [("add", a + b), ("sub", a - b), ("mul", a * b), ("div", a / b)]:
        cases += _measured(f"extreme:{name}", node)
        cases += _held(f"extreme:{name}:infinite", node.is_in([math.inf, -math.inf]))
        cases += _held(f"extreme:{name}:zero", node.eq(0.0))
    cases += _held("extreme:near", a.near(b, within=1e308))
    return tuple(cases)


def _path_cases() -> tuple[Case, ...]:
    """Failing rows, scopes and a where: the paths a run's checks take."""
    c = ir.col
    return (
        Case("failing:missing_text", failing=c("s").is_null()),
        Case("failing:float32", failing=c("h").gt(1.0)),
        Case("failing:overflow", failing=(c("i") + c("j")).gt(0)),
        Case(
            "failing:scoped",
            failing=c("b").eq(True),
            scope=c("day").eq(date(2026, 11, 12)),
        ),
        Case(
            "scoped:count",
            metric=ir.count_where(c("g").gt(1.0)),
            scope=c("day").eq(date(2026, 11, 12)),
        ),
        Case("rows", metric=ir.row_count()),
    )


TABLES = [
    *_aggregation_tables(),
    Table("expressions", _wide, _expression_cases()),
    Table("float_extremes", _extremes, _extreme_cases()),
    Table("regex", _texts, _regex_cases()),
    Table("paths", _wide, _path_cases(), failing_rows_limit=3),
    Table(
        "where",
        _wide,
        (Case("rows", metric=ir.row_count()), *_path_cases()[:2]),
        where=ir.col("j").ge(1),
    ),
]


def _plan(cases: Sequence[Case], limit: int | None) -> Plan:
    keys = {f"k{index}": case for index, case in enumerate(cases)}
    return Plan(
        metrics={k: c.metric for k, c in keys.items() if c.metric is not None},
        failing_rows={k: c.failing for k, c in keys.items() if c.failing is not None},
        failing_rows_limit=limit,
        scopes={k: case.scope for k, case in keys.items() if case.scope is not None},
    )


def _held_by(engine: NativeRuntime, table: pa.Table, case: Case) -> bool:
    nodes = [n for n in (case.metric, case.failing, case.scope) if n is not None]
    if not set(ir.referenced_columns(*nodes)) <= set(table.column_names):
        return False
    for node in (n for root in nodes for n in ir.walk(root)):
        if isinstance(node, engine.unsupported):
            return False
        if isinstance(node, ir.Lit) and not engine.holds_literal(node.value):
            return False
    return True


def _stored(engine: NativeRuntime, table: pa.Table) -> pa.Table:
    """The table as the engine holds it: its columns, values and types."""
    held = [f.name for f in table.schema if engine.holds(f.type)]
    narrowed = engine.narrow(table.select(held))
    types = []
    for column in narrowed.schema:
        stored = engine.stores(column.type)
        assert stored is not None
        types.append(column.with_type(stored))
    return narrowed.cast(pa.schema(types), safe=True)


def _differs(
    case: Case, key: str, engine: Any, polars: Any, rows: list[Any]
) -> str | None:
    """Why an engine's result for a key differs from Polars', or None."""
    engine_error, polars_error = engine.errors.get(key), polars.errors.get(key)
    if engine_error is not None or polars_error is not None:
        if (engine_error is None) != (polars_error is None):
            return (
                f"engine {'error: ' + str(engine_error) if engine_error else 'value'}, "
                f"polars {'error: ' + str(polars_error) if polars_error else 'value'}"
            )
        return None
    if case.metric is None:
        return None
    got, expected = engine.values[key], polars.values[key]
    if isinstance(case.metric, ir.Mean) and isinstance(expected, float):
        operand = case.metric.operand
        values = [evaluate(operand, rows, i) for i in range(len(rows))]
        return None if within_mean_accuracy(got, values) else f"{got!r} != {expected!r}"
    return None if same(got, expected) else f"{got!r} != {expected!r}"


@pytest.mark.parametrize("table", TABLES, ids=[t.name for t in TABLES])
def test_engine_computes_what_polars_does(engine: NativeRuntime, table: Table) -> None:
    data = _stored(engine, table.data())
    cases = [case for case in table.cases if _held_by(engine, data, case)]
    if not cases:
        pytest.skip(f"{engine.name} holds none of these columns")
    plan = _plan(cases, table.failing_rows_limit)
    got = compute(engine, data, plan, table.where)
    expected = compute(PolarsRuntime(), data, plan, table.where)
    rows = data.to_pylist()
    differences = {}
    for index, case in enumerate(cases):
        problem = _differs(case, f"k{index}", got, expected, rows)
        if problem is not None:
            differences[case.id] = problem
    assert got.row_count == expected.row_count
    if got.failing_rows is not None and expected.failing_rows is not None:
        assert same_rows(
            got.failing_rows.rows.to_pylist(), expected.failing_rows.rows.to_pylist()
        ), "failing rows differ"
        assert {k: v.to_pylist() for k, v in got.failing_rows.indices.items()} == {
            k: v.to_pylist() for k, v in expected.failing_rows.indices.items()
        }
    known = [k for k in KNOWN.get(engine.name, ()) if _applies(k, cases)]
    assert {
        case: problem
        for case, problem in differences.items()
        if not any(_explains(k, case, problem) for k in known)
    } == {}
    for entry in known:
        assert any(_explains(entry, c, p) for c, p in differences.items()), (
            f"no longer differs: {entry.reason}"
        )


def _applies(known: Known, cases: Sequence[Case]) -> bool:
    return any(re.match(known.cases, case.id) for case in cases)


def _explains(known: Known, case: str, problem: str) -> bool:
    return bool(re.match(known.cases, case)) and known.error in problem


def test_every_case_is_named_once() -> None:
    for table in TABLES:
        ids = [case.id for case in table.cases]
        assert len(ids) == len(set(ids)), table.name
