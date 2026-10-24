import sqlite3
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest
from support.sql import SQLiteDialect

from quollara.core import ir
from quollara.core.sql import SqlCompiler, UnsupportedSqlError, unused_identifier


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
        ("data",),
        "_id",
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
        query = SqlCompiler(SQLiteDialect(), schema, ("data",), "_id").predicate(
            ir.col("status").eq("paid")
        )
        assert connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone() == (3, 0)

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

    def test_nested_windows_are_projected_before_aggregation(
        self, connection: sqlite3.Connection
    ) -> None:
        query = compiler().metric(
            ir.count_where(ir.is_duplicated(ir.is_duplicated(ir.col("odd name"))))
        )
        assert connection.execute(query.text).fetchone() == (4, 0)

    def test_literals_are_parameters_and_cannot_change_sql(
        self, connection: sqlite3.Connection
    ) -> None:
        text = "paid' OR 1=1 --"
        query = compiler().predicate(ir.col("status").eq(text))
        assert text not in query.text
        assert connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone() == (0, 0)

    def test_positions_preserve_order_and_limit(
        self, connection: sqlite3.Connection
    ) -> None:
        query = compiler().positions(ir.col("status").eq("paid"), limit=2)
        assert connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchall() == [(0,), (2,)]

    def test_constant_expressions_keep_relation_cardinality(
        self, connection: sqlite3.Connection
    ) -> None:
        query = compiler().metrics([ir.count(ir.lit(1)), ir.row_count()])
        params = {p.name: p.value for p in query.parameters}
        assert connection.execute(query.text, params).fetchone() == (4, 0, 4, 0)
        connection.execute("DELETE FROM data")
        assert connection.execute(query.text, params).fetchone() == (0, 0, 0, 0)

    def test_empty_batches_and_negative_limits_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            compiler().metrics([])
        with pytest.raises(ValueError, match="negative"):
            compiler().positions(ir.lit(True), limit=-1)

    def test_unknown_dialect_nodes_are_explicit(self) -> None:
        with pytest.raises(UnsupportedSqlError, match="cannot lower"):
            compiler().predicate(ir.col("status").matches("a"))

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
            SqlCompiler(SQLiteDialect(), schema, ("data",), "_id").metric(
                ir.count(ir.col("geo"))
            )

    def test_large_integer_literals_keep_exact_transport(self) -> None:
        query = compiler().predicate(ir.lit(2**100).gt(1))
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
        compiler = SqlCompiler(SQLiteDialect(), schema, ("data",), "_id")
        good = ir.col("nested").field("good")
        query = compiler.metric(ir.count_where(good.eq(3)))
        assert connection.execute(
            query.text, {p.name: p.value for p in query.parameters}
        ).fetchone() == (4, 0)
        for operand in (ir.col("nested").field("bad"), ir.col("nested")):
            with pytest.raises(UnsupportedSqlError, match="JSON"):
                compiler.metrics([ir.count(good), ir.count(operand)])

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
            SqlCompiler(SQLiteDialect(), schema, ("data",), "_id").metric(
                ir.count(ir.col("items").list_get(0))
            )

    def test_decimal_exponents_are_normalized_without_rounding(self) -> None:
        query = compiler().predicate(ir.lit(Decimal("1E+3")).eq(Decimal("1000")))
        assert query.parameters[0].type == pa.decimal128(4, 0)
        assert query.parameters[0].value == Decimal("1000")

    def test_unrepresentable_literals_fail_explicitly(self) -> None:
        with pytest.raises(UnsupportedSqlError, match="literal"):
            compiler().predicate(ir.lit(10**100).eq(1))


class TestUnusedIdentifier:
    def test_case_folding_and_repeated_collisions_are_avoided(self) -> None:
        assert unused_identifier("_value", ["_VALUE", "__value"]) == "___value"
