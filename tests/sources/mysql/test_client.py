from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pyarrow as pa
import pymysql  # type: ignore[import-untyped]
import pytest

from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    SourceError,
)
from quollara.core.result import Consistency
from quollara.core.sql import SqlParameter, SqlQuery, SqlQueryError
from quollara.sources import MySQL
from quollara.sources.mysql._client import _failure, _text

_TIMESTAMP, _LONGLONG = 7, 8


class FakeMySQL:
    """A PyMySQL connection that answers the client from fixed rows."""

    def __init__(self) -> None:
        self.info = {"version": "8.4.7", "db": "sales"}
        self.table: list[dict[str, str | None]] = [
            {"kind": "BASE TABLE", "engine": "InnoDB"}
        ]
        self.columns: list[dict[str, Any]] = [
            {
                "name": "id",
                "type": "bigint",
                "column_type": "bigint",
                "precision": 19,
                "scale": 0,
                "nullable": "NO",
            },
            {
                "name": "price",
                "type": "float",
                "column_type": "float",
                "precision": 12,
                "scale": None,
                "nullable": "YES",
            },
        ]
        self.rows: list[dict[str, Any]] = [{"id": 1, "price": 2.5}]
        self.types: dict[str, int] = {}
        self.failures: dict[str, BaseException] = {}
        self.statements: list[tuple[str, list[str | None] | None]] = []
        self.autocommitted = False
        self.closed = False

    def autocommit(self, value: bool) -> None:
        self.autocommitted = value

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        cursor = SimpleNamespace(description=None)

        def execute(text: str, values: list[str | None] | None = None) -> None:
            self.statements.append((text, values))
            for word, failure in self.failures.items():
                if word in text:
                    raise failure
            if "VERSION()" in text:
                rows: list[dict[str, Any]] = [self.info]
            elif "information_schema.TABLES" in text:
                rows = self.table
            elif "information_schema.COLUMNS" in text:
                rows = self.columns
            elif text.startswith("SELECT") and "LIMIT 0" not in text:
                rows = self.rows
            else:
                rows = []
            cursor.description = (
                [(name, self.types.get(name, _LONGLONG)) for name in rows[0]]
                if rows
                else None
            )
            cursor.fetchall = lambda: [tuple(row.values()) for row in rows]

        cursor.execute = execute
        yield cursor

    def close(self) -> None:
        self.closed = True

    def ran(self, word: str) -> list[str]:
        return [text for text, _ in self.statements if word in text]


@pytest.fixture
def server() -> FakeMySQL:
    return FakeMySQL()


def table(server: FakeMySQL, **kwargs: Any) -> Any:
    return MySQL(connect=lambda: server).table("orders", database="sales", **kwargs)


class TestOpenTable:
    def test_takes_the_snapshot_then_the_tables_lock(self, server: FakeMySQL) -> None:
        with table(server, order_by=["id"]).open_sql() as relation:
            assert relation.schema.names == ["id", "price"]
            assert relation.snapshot.consistency is Consistency.TRANSACTION
            assert relation.snapshot.name == "mysql://sales/orders"
        texts = [text for text, _ in server.statements]
        start = texts.index("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        assert texts[start + 1] == 'SELECT 1 FROM "sales"."orders" LIMIT 0'
        assert "ANSI_QUOTES" in texts[0]
        assert "time_zone = '+00:00'" in texts[0]
        assert texts[-1] == "ROLLBACK"
        assert server.autocommitted
        assert server.closed

    def test_reads_single_precision_floats_widened_in_mysql(
        self, server: FakeMySQL
    ) -> None:
        with table(server).open_sql() as relation:
            assert relation.source.text == (
                '(SELECT "id", CAST("price" AS DOUBLE) AS "price" '
                'FROM "sales"."orders") AS _quollara_rows'
            )

    def test_binds_parameters_and_keeps_other_percent_signs(
        self, server: FakeMySQL
    ) -> None:
        with table(server).open_sql() as relation:
            query = SqlQuery(
                "SELECT DATE_FORMAT(x, '%Y') FROM t WHERE x > \x01p0\x01",
                (SqlParameter("p0", 5, pa.int64()),),
            )
            relation.query(query)

        text, values = server.statements[-2]
        assert text == "SELECT DATE_FORMAT(x, '%%Y') FROM t WHERE x > %s"
        assert values == ["5"]

    def test_reads_a_timestamp_as_a_moment_in_utc(self, server: FakeMySQL) -> None:
        server.rows = [{"m": datetime(2026, 11, 12, 5)}]
        server.types = {"m": _TIMESTAMP}

        with table(server).open_sql() as relation:
            rows = relation.query(SqlQuery("SELECT m FROM t"))

        assert rows == [{"m": datetime(2026, 11, 12, 5, tzinfo=UTC)}]

    def test_a_table_not_there_is_not_found(self, server: FakeMySQL) -> None:
        server.table = []

        with (
            pytest.raises(DatasetNotFoundError, match=r"no table sales\.orders"),
            table(server).open_sql(),
        ):
            pass
        assert server.closed

    @pytest.mark.parametrize(
        ("change", "message"),
        [
            ({"info": {"version": "11.4.2-MariaDB", "db": "x"}}, "MariaDB"),
            ({"info": {"version": "8.0.16", "db": "x"}}, "8.0.17 or newer"),
            ({"table": [{"kind": "BASE TABLE", "engine": "MyISAM"}]}, "only InnoDB"),
        ],
    )
    def test_refuses_what_it_cannot_read_consistently(
        self, server: FakeMySQL, change: dict[str, Any], message: str
    ) -> None:
        for name, value in change.items():
            setattr(server, name, value)

        with (
            pytest.raises(SourceError, match=message) as refused,
            table(server).open_sql(),
        ):
            pass
        assert refused.value.error_type is ErrorType.NOT_SUPPORTED

    def test_a_view_is_read_whatever_its_tables(self, server: FakeMySQL) -> None:
        server.table = [{"kind": "VIEW", "engine": None}]

        with table(server).open_sql() as relation:
            assert relation.schema.names == ["id", "price"]


class TestRelation:
    def test_a_rejected_query_fails_only_itself(self, server: FakeMySQL) -> None:
        with table(server).open_sql() as relation:
            server.failures["1/0"] = pymysql.err.DataError(1690, "out of range")
            with pytest.raises(SqlQueryError, match="MySQL reported 1690"):
                relation.query(SqlQuery("SELECT 1/0"))
            del server.failures["1/0"]
            assert relation.query(SqlQuery("SELECT * FROM t")) == server.rows

    def test_a_deadlock_ends_the_read(self, server: FakeMySQL) -> None:
        with table(server).open_sql() as relation:
            server.failures["SELECT * FROM t"] = pymysql.err.OperationalError(
                1213, "deadlock"
            )
            with pytest.raises(ExecutionError) as failed:
                relation.query(SqlQuery("SELECT * FROM t"))
            del server.failures["SELECT * FROM t"]
            with pytest.raises(ExecutionError, match="released"):
                relation.query(SqlQuery("SELECT * FROM t"))
        assert failed.value.error_type is ErrorType.UNAVAILABLE

    def test_leaves_out_a_column_it_cannot_read(self, server: FakeMySQL) -> None:
        shape = {"type": "geometry", "column_type": "geometry"}
        server.columns.append({**server.columns[0], "name": "shape", **shape})
        # The failing rows' query selects only the columns it can read.
        server.rows = [{"id": 1, "price": 2.5, "_flag": 1}]

        with table(server).open_sql() as relation:
            fetched = relation.fetch(SqlQuery("SELECT * FROM t"))

        assert fetched.column_names == ["id", "price", "_flag"]

    def test_fetches_json_as_its_text(self, server: FakeMySQL) -> None:
        doc = {"type": "json", "column_type": "json"}
        server.columns.append({**server.columns[0], "name": "doc", **doc})
        server.rows = [{"id": 1, "price": 2.5, "doc": '{"a": 1}', "_flag": 1}]

        with table(server).open_sql() as relation:
            fetched = relation.fetch(SqlQuery("SELECT * FROM t"))

        assert fetched.schema.field("doc").type == pa.json_()
        assert fetched.column("doc").to_pylist() == ['{"a": 1}']

    def test_fetches_rows_with_their_declared_types(self, server: FakeMySQL) -> None:
        server.rows = [{"id": 1, "price": 2.5, "_flag": 1}]

        with table(server).open_sql() as relation:
            fetched = relation.fetch(SqlQuery("SELECT * FROM t"))

        assert fetched.schema.field("price").type == pa.float32()
        assert fetched.column("_flag").type == pa.int64()


class TestText:
    @pytest.mark.parametrize(
        ("value", "text"),
        [
            (None, None),
            (True, "1"),
            (1.5, "1.5"),
            (Decimal("1E+3"), "1000"),
            (date(2026, 11, 12), "2026-11-12"),
            (datetime(2026, 11, 12, 5), "2026-11-12 05:00:00.000000"),
            (
                datetime(2026, 11, 12, 5, tzinfo=UTC),
                "2026-11-12 05:00:00.000000",
            ),
            (time(5, 41, 9), "05:41:09"),
        ],
    )
    def test_sends_each_literal_as_exact_text(self, value: object, text: str) -> None:
        assert _text(value) == text


class TestFailure:
    @pytest.mark.parametrize(
        ("code", "error_type", "said"),
        [
            (1146, ErrorType.NOT_FOUND, "could not find the table"),
            (1142, ErrorType.PERMISSION_DENIED, "denied the read"),
            (1045, ErrorType.PERMISSION_DENIED, "refused the login"),
            (3024, ErrorType.TIMED_OUT, "stopped the query at the time limit"),
            (2003, ErrorType.UNAVAILABLE, "could not be reached"),
        ],
    )
    def test_says_what_a_code_means(
        self, code: int, error_type: ErrorType, said: str
    ) -> None:
        error = _failure(pymysql.err.OperationalError(code, "quotes the data"))

        assert error.error_type is error_type
        assert said in str(error)
        assert "quotes the data" not in str(error)
