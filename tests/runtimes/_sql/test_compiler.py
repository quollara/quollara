import re
import sqlite3
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest
from support.sql import SQLiteDialect

from quollara.core import arrow, ir
from quollara.core.sql import SqlQuery
from quollara.runtimes._sql.compiler import SqlCompiler, UnsupportedSqlError


@pytest.fixture
def connection() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute('CREATE TABLE data (_id INTEGER, "odd name" TEXT, status TEXT)')
    conn.executemany(
        "INSERT INTO data VALUES (?, ?, ?)",
        [
            (0, "A", "paid"),
            (1, "A", "new"),
            (2, "B", "paid"),
            (3, "B", "paid"),
        ],
    )
    return conn


def compiler() -> SqlCompiler:
    return SqlCompiler(
        SQLiteDialect(),
        pa.schema([("odd name", pa.string()), ("status", pa.string())]),
        SqlQuery('"data"'),
        ("_id",),
    )


class TestSqlCompiler:
    def test_generated_aliases_avoid_case_insensitive_collisions(
        self, connection: sqlite3.Connection
    ) -> None:
        connection.execute('ALTER TABLE data ADD COLUMN "_SQL_VALUE" INTEGER')
        fields: list[pa.Field[Any]] = [
            pa.field("_SQL_VALUE", pa.int64()),
            pa.field("status", pa.string()),
        ]
        schema = pa.schema(fields)
        query = SqlCompiler(
            SQLiteDialect(), schema, SqlQuery('"data"'), ("_id",)
        ).metric(ir.count_where(ir.col("status").eq("paid")))
        assert connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone() == (3, 0)

    def test_a_columns_markers_are_missing_in_every_expression(
        self, connection: sqlite3.Connection
    ) -> None:
        status = ir.Col("status", missing=ir.Markers(values=("new",)))
        query = compiler().metrics(
            [
                (ir.count_where(status.is_null()), None),
                (ir.count_where(status.eq("paid")), None),
                (ir.count(status), None),
            ]
        )

        row = connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone()

        # "new" is missing: null-tested, never equal, and not counted. Each
        # metric is followed by its errors.
        assert row is not None
        assert row[::2] == (1, 3, 3)

    def test_scopes_are_applied_before_windows(
        self, connection: sqlite3.Connection
    ) -> None:
        query = compiler().metric(
            ir.count_where(ir.is_duplicated(ir.col("odd name"))),
            ir.col("status").eq("paid"),
        )
        actual = connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone()
        assert actual == (2, 0)

    def test_each_scope_masks_the_rows_it_does_not_select(
        self, connection: sqlite3.Connection
    ) -> None:
        # Rows: A paid, A new, B paid, B paid. Duplicates within a scope are
        # counted among its rows only: among paid rows only B repeats.
        name, status = ir.col("odd name"), ir.col("status")
        duplicated = ir.count_where(ir.is_duplicated(name))
        paid, new, void = status.eq("paid"), status.eq("new"), status.eq("void")
        query = compiler().metrics(
            [
                (duplicated, None),
                (duplicated, paid),
                (duplicated, new),
                (ir.row_count(), paid),
                (ir.row_count(), void),
                (ir.count(name), new),
                (ir.count_where(name.eq("A")), paid),
            ]
        )
        row = connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone()
        assert row[0::2] == (4, 2, 0, 3, 0, 1, 1)
        assert row[1::2] == (0,) * 7
        assert query.text.count("SELECT") == query.text.count("SELECT *") + 1

    def test_a_scope_ignores_errors_and_missing_values_outside_it(
        self, connection: sqlite3.Connection
    ) -> None:
        connection.execute("CREATE TABLE numbers (_id INTEGER, n INTEGER, s TEXT)")
        connection.executemany(
            "INSERT INTO numbers VALUES (?, ?, ?)",
            [(0, 2**63 - 1, "new"), (1, 1, "paid"), (2, 5, None)],
        )
        n, s = ir.col("n"), ir.col("s")
        overflow = ir.count_where((n + 1).gt(0))
        fields: list[pa.Field[Any]] = [
            pa.field("n", pa.int64()),
            pa.field("s", pa.string()),
        ]
        query = SqlCompiler(
            SQLiteDialect(), pa.schema(fields), SqlQuery('"numbers"'), ("_id",)
        ).metrics(
            [(overflow, None), (overflow, s.eq("paid")), (ir.row_count(), s.ne("new"))]
        )
        # Unscoped, row 0 overflows: an error, so its count of 3 is never
        # reported. The paid scope leaves row 0 out, and a missing status
        # selects nothing.
        row = connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone()
        assert row == (3, 1, 1, 0, 1, 0)

    def test_nested_windows_are_projected_before_aggregation(
        self, connection: sqlite3.Connection
    ) -> None:
        query = compiler().metric(
            ir.count_where(ir.is_duplicated(ir.is_duplicated(ir.col("odd name"))))
        )
        assert connection.execute(query.text).fetchone() == (4, 0)

    def test_stages_follow_expression_depth_not_the_number_of_metrics(
        self, connection: sqlite3.Connection
    ) -> None:
        # Engines limit query depth: Spark stops resolving at 100 iterations.
        values = ["paid", "new", *(f"other {i}" for i in range(198))]
        query = compiler().metrics(
            [(ir.count_where(ir.col("status").eq(value)), None) for value in values]
        )
        # The table, then its column and literals, then the comparisons.
        assert query.text.count(" AS (SELECT") == 3
        row = connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone()
        assert row[0::2] == (3, 1, *[0] * 198)
        assert row[1::2] == (0,) * 200

    def test_literals_are_parameters_and_cannot_change_sql(
        self, connection: sqlite3.Connection
    ) -> None:
        text = "paid' OR 1=1 --"
        query = compiler().metric(ir.count_where(ir.col("status").eq(text)))
        assert text not in query.text
        assert connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone() == (0, 0)

    def test_failing_rows_select_each_row_once_with_its_conditions(
        self, connection: sqlite3.Connection
    ) -> None:
        query, flags = compiler().failing_rows(
            {
                "paid": ir.col("status").eq("paid"),
                "a": ir.col("odd name").eq("A"),
                "paid b": ir.col("odd name").eq("B"),
            },
            {"paid b": ir.col("status").eq("paid")},
            limit=2,
        )
        rows = connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchall()
        assert list(flags) == ["paid", "a", "paid b"]
        # Rows 0 and 2 are the first two paid; 0 and 1 are the A rows; 2 and
        # 3 are the paid B rows. Each row comes once, in read order.
        assert rows == [
            ("A", "paid", 1, 1, 0),
            ("A", "new", 0, 1, 0),
            ("B", "paid", 1, 0, 1),
            ("B", "paid", 0, 0, 1),
        ]

    def test_failing_rows_leave_out_columns_quollara_cannot_read(
        self, connection: sqlite3.Connection
    ) -> None:
        status = arrow.unsupported("status", "status_enum", "status is an enum")
        query, _ = SqlCompiler(
            SQLiteDialect(),
            pa.schema([pa.field("odd name", pa.string()), status]),
            SqlQuery('"data"'),
            ("_id",),
        ).failing_rows({"a": ir.col("odd name").eq("A")}, {}, limit=None)

        rows = connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchall()
        assert rows == [("A", 1), ("A", 1)]

    def test_many_conditions_keep_every_generated_name_short(
        self, connection: sqlite3.Connection
    ) -> None:
        # Names grew by a character each, until PostgreSQL's 63-byte cut made
        # two of them one, and the failing rows of a large suite were lost.
        conditions = {
            f"check {i}": ir.col("odd name").eq("A" if i % 2 == 0 else "B")
            for i in range(60)
        }

        query, flags = compiler().failing_rows(conditions, {}, limit=2)

        names = re.findall(r'AS "([^"]+)"', query.text)
        assert len(names) > 120
        assert max(len(name.encode()) for name in names) <= 63
        rows = connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchall()
        # The A rows meet the even conditions, the B rows the odd ones.
        a, b = (1, 0) * 30, (0, 1) * 30
        assert len(flags) == 60
        assert rows == [
            ("A", "paid", *a),
            ("A", "new", *a),
            ("B", "paid", *b),
            ("B", "paid", *b),
        ]

    def test_unlimited_failing_rows_are_selected_without_stage_ordering(
        self, connection: sqlite3.Connection
    ) -> None:
        # T-SQL orders a WITH stage only with TOP; the final query orders.
        query, _ = compiler().failing_rows(
            {"paid": ir.col("status").eq("paid")}, {}, limit=None
        )
        assert query.text.count("ORDER BY") == 1
        rows = connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchall()
        assert [row[1] for row in rows] == ["paid", "paid", "paid"]

    def test_constant_expressions_keep_relation_cardinality(
        self, connection: sqlite3.Connection
    ) -> None:
        query = compiler().metrics(
            [(ir.count(ir.lit(1)), None), (ir.row_count(), None)]
        )
        params = {p.name: p.value for p in query.parameters}
        assert connection.execute(query.text, params).fetchone() == (4, 0, 4, 0)
        connection.execute("DELETE FROM data")
        assert connection.execute(query.text, params).fetchone() == (0, 0, 0, 0)

    def test_empty_batches_and_negative_limits_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            compiler().metrics([])
        with pytest.raises(ValueError, match="empty"):
            compiler().failing_rows({}, {}, None)
        with pytest.raises(ValueError, match="negative"):
            compiler().failing_rows({"all": ir.lit(True)}, {}, -1)

    def test_unknown_dialect_nodes_are_explicit(self) -> None:
        with pytest.raises(UnsupportedSqlError, match="cannot lower"):
            compiler().metric(ir.count_where(ir.col("status").str_len().gt(1)))

    def test_unsupported_columns_are_not_treated_as_text(self) -> None:
        schema = pa.schema(
            [
                pa.field(
                    "geo",
                    pa.string(),
                    metadata={b"quollara:unsupported": b"unsupported GEOGRAPHY"},
                )
            ]
        )
        with pytest.raises(UnsupportedSqlError, match="GEOGRAPHY"):
            SqlCompiler(SQLiteDialect(), schema, SqlQuery('"data"'), ("_id",)).metric(
                ir.count(ir.col("geo"))
            )

    def test_large_integer_literals_keep_exact_transport(self) -> None:
        query = compiler().metric(ir.count_where(ir.lit(2**100).gt(1)))
        assert query.parameters[0].value == Decimal(2**100)
        assert pa.types.is_decimal256(query.parameters[0].type)

    def test_supported_leaf_can_be_checked_beside_an_unsupported_sibling(
        self, connection: sqlite3.Connection
    ) -> None:
        connection.execute("ALTER TABLE data ADD COLUMN nested TEXT")
        connection.execute("UPDATE data SET nested = ?", ('{"good": 3, "bad": {}}',))
        schema = pa.schema(
            [
                pa.field(
                    "nested",
                    pa.struct(
                        [
                            pa.field("good", pa.int64()),
                            pa.field(
                                "bad",
                                pa.string(),
                                metadata={b"quollara:unsupported": b"JSON"},
                            ),
                        ]
                    ),
                    metadata={b"quollara:unsupported": b"JSON"},
                )
            ]
        )
        compiler = SqlCompiler(SQLiteDialect(), schema, SqlQuery('"data"'), ("_id",))
        good = ir.col("nested").field("good")
        query = compiler.metric(ir.count_where(good.eq(3)))
        assert connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone() == (4, 0)
        for operand in (ir.col("nested").field("bad"), ir.col("nested")):
            with pytest.raises(UnsupportedSqlError, match="JSON"):
                compiler.metrics([(ir.count(good), None), (ir.count(operand), None)])

    def test_indexed_unsupported_values_keep_their_logical_marker(self) -> None:
        marker = {b"quollara:unsupported": b"JSON"}
        schema = pa.schema(
            [
                pa.field(
                    "items",
                    pa.list_(pa.field("item", pa.string(), metadata=marker)),
                    metadata=marker,
                )
            ]
        )
        with pytest.raises(UnsupportedSqlError, match="JSON"):
            SqlCompiler(SQLiteDialect(), schema, SqlQuery('"data"'), ("_id",)).metric(
                ir.count(ir.col("items").list_get(0))
            )

    def test_decimal_exponents_are_normalized_without_rounding(self) -> None:
        query = compiler().metric(
            ir.count_where(ir.lit(Decimal("1E+3")).eq(Decimal("1000")))
        )
        assert query.parameters[0].type == pa.decimal128(4, 0)
        assert query.parameters[0].value == Decimal("1000")

    def test_unrepresentable_literals_fail_explicitly(self) -> None:
        with pytest.raises(UnsupportedSqlError, match="literal"):
            compiler().metric(ir.count_where(ir.lit(10**100).eq(1)))

    def test_invalid_unicode_literals_are_unsupported_expressions(self) -> None:
        with pytest.raises(UnsupportedSqlError, match="literal"):
            compiler().metric(ir.count_where(ir.lit("\ud800").eq("x")))

    @pytest.mark.parametrize("all_", [False, True])
    def test_element_scopes_preserve_nulls_identity_and_parent_references(
        self, connection: sqlite3.Connection, all_: bool
    ) -> None:
        connection.execute("CREATE TABLE arrays (_id INTEGER, x TEXT, cutoff INTEGER)")
        connection.executemany(
            "INSERT INTO arrays VALUES (?, ?, ?)",
            [
                (0, None, 0),
                (1, "[]", 0),
                (2, "[null]", 0),
                (3, "[1,null]", 0),
                (4, "[-1,null]", 0),
                (5, "[1,-1]", 0),
                (6, "[1]", 2),
            ],
        )
        x = ir.col("x")

        def predicate(item: ir.Expr) -> ir.Expr:
            return item.gt(ir.col("cutoff"))

        expression = x.list_all(predicate) if all_ else x.list_any(predicate)
        schema = pa.schema([("x", pa.list_(pa.int64())), ("cutoff", pa.int64())])
        sql = SqlCompiler(SQLiteDialect(), schema, SqlQuery('"arrays"'), ("_id",))
        query = sql.metrics(
            [
                (ir.count_where(expression), None),
                (ir.count_where(expression.is_null()), None),
            ]
        )
        assert connection.execute(query.text).fetchone() == (
            (1, 0, 3, 0) if all_ else (2, 0, 3, 0)
        )

    @pytest.mark.parametrize("depth", [1, 4, 12])
    def test_nested_predicates_preserve_bindings_without_exponential_sql(
        self, connection: sqlite3.Connection, depth: int
    ) -> None:
        import json

        dtype: pa.DataType = pa.int64()
        value: Any = 1
        for _ in range(depth):
            dtype = pa.list_(pa.struct([("values", dtype)]))
            value = [{"values": value}]
        connection.execute("CREATE TABLE arrays (_id INTEGER, x TEXT)")
        connection.executemany(
            "INSERT INTO arrays VALUES (?, ?)", [(0, json.dumps(value)), (1, None)]
        )

        def predicate(operand: ir.Expr, remaining: int) -> ir.Expr:
            if not remaining:
                return operand.gt(0)
            return operand.list_all(
                lambda item: predicate(item.field("values"), remaining - 1)
            )

        query = SqlCompiler(
            SQLiteDialect(), pa.schema([("x", dtype)]), SqlQuery('"arrays"'), ("_id",)
        ).metric(ir.count_where(predicate(ir.col("x"), depth)))
        # This literal is bound only once and appears only once regardless of
        # nesting depth: the reduction reuses its body's projected verdict.
        assert query.text.count(":p0") == 1
        assert connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone() == (1, 0)


class TestCondition:
    def test_selects_rows_with_its_own_parameters(
        self, connection: sqlite3.Connection
    ) -> None:
        text = "paid' OR 1=1 --"
        schema = pa.schema([("odd name", pa.string()), ("status", pa.string())])
        status = ir.col("status")
        where = (status.eq("paid") | status.eq(text)) & ir.col("odd name").eq("B")

        condition = SqlCompiler.condition(SQLiteDialect(), schema, where)

        assert text not in condition.text
        assert [p.name for p in condition.parameters] == ["w0", "w1", "w2"]
        selected = connection.execute(
            f"SELECT _id FROM data WHERE {condition.text}",
            {p.name: p.value for p in condition.parameters},
        ).fetchall()
        assert selected == [(2,), (3,)]

    @pytest.mark.parametrize(
        ("where", "selected"),
        [
            (~ir.col("status").eq("paid"), [(1,)]),
            (ir.col("status").is_null(), [(4,)]),
        ],
        ids=["negation", "is-null"],
    )
    def test_a_missing_value_leaves_its_row_out(
        self,
        connection: sqlite3.Connection,
        where: ir.Expr,
        selected: list[tuple[int]],
    ) -> None:
        connection.execute("INSERT INTO data VALUES (4, 'C', NULL)")
        schema = pa.schema([("odd name", pa.string()), ("status", pa.string())])

        condition = SqlCompiler.condition(SQLiteDialect(), schema, where)

        assert (
            connection.execute(
                f"SELECT _id FROM data WHERE {condition.text}",
                {p.name: p.value for p in condition.parameters},
            ).fetchall()
            == selected
        )

    def test_list_predicates_read_the_row_they_test(
        self, connection: sqlite3.Connection
    ) -> None:
        connection.execute("CREATE TABLE arrays (_id INTEGER, x TEXT, cutoff INTEGER)")
        connection.executemany(
            "INSERT INTO arrays VALUES (?, ?, ?)",
            [(0, "[1,3]", 2), (1, "[1,3]", 3), (2, None, 0), (3, "[]", 0)],
        )
        schema = pa.schema([("x", pa.list_(pa.int64())), ("cutoff", pa.int64())])
        where = ir.col("x").list_any(lambda item: item.gt(ir.col("cutoff")))

        condition = SqlCompiler.condition(SQLiteDialect(), schema, where)

        selected = connection.execute(
            f"SELECT _id FROM arrays WHERE {condition.text}",
            {p.name: p.value for p in condition.parameters},
        ).fetchall()
        assert selected == [(0,)]

    def test_queries_over_a_selected_read_keep_both_sets_of_parameters(
        self, connection: sqlite3.Connection
    ) -> None:
        schema = pa.schema([("odd name", pa.string()), ("status", pa.string())])
        condition = SqlCompiler.condition(
            SQLiteDialect(), schema, ir.col("status").eq("paid")
        )
        source = SqlQuery(
            f'(SELECT * FROM "data" WHERE {condition.text})', condition.parameters
        )

        query = SqlCompiler(SQLiteDialect(), schema, source, ("_id",)).metric(
            ir.count_where(ir.col("odd name").eq("A"))
        )

        assert [p.name for p in query.parameters] == ["w0", "p1"]
        values = {p.name: p.value for p in query.parameters}
        assert connection.execute(query.text, values).fetchone() == (1, 0)

    @pytest.mark.parametrize(
        ("where", "reason"),
        [
            (~ir.is_duplicated(ir.col("status")), "cannot compare rows"),
            ((ir.col("n") + ir.col("n")).gt(0), "cannot fail on a row"),
        ],
        ids=["window", "row-error"],
    )
    def test_refuses_what_a_read_cannot_apply(
        self, where: ir.Expr, reason: str
    ) -> None:
        fields: list[tuple[str, pa.DataType]] = [
            ("status", pa.string()),
            ("n", pa.int64()),
        ]
        schema = pa.schema(fields)

        with pytest.raises(UnsupportedSqlError, match=reason):
            SqlCompiler.condition(SQLiteDialect(), schema, where)

    def test_columns_the_engine_cannot_read_are_refused(self) -> None:
        unsupported = {b"quollara:unsupported": b"unsupported GEOGRAPHY"}
        schema = pa.schema([pa.field("geo", pa.string(), metadata=unsupported)])

        with pytest.raises(UnsupportedSqlError, match="GEOGRAPHY"):
            SqlCompiler.condition(SQLiteDialect(), schema, ir.col("geo").is_null())
