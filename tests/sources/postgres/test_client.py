import math
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import psycopg
import pyarrow as pa
import pytest

from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    SourceError,
)
from quollara.core.result import Consistency, SourceKind
from quollara.core.sql import SqlParameter, SqlQuery, SqlQueryError
from quollara.sources import PostgreSQL
from quollara.sources.postgres._client import _failure, _text


class _Failed(psycopg.Error):
    def __init__(self, sqlstate: str | None) -> None:
        # psycopg reads the state while the error is made.
        self._state = sqlstate
        super().__init__("the message can quote the data")

    @property
    def sqlstate(self) -> str | None:  # type: ignore[override]
        return self._state


class FakePostgres:
    """A psycopg connection that answers the client's queries from fixed rows.

    It records every statement, in order, and fails the statements its
    ``failures`` name, by a word they contain.
    """

    def __init__(self) -> None:
        self.info = {
            "db": "sales",
            "version": 170012,
            "engine_version": "17.12",
            "encoding": "UTF8",
        }
        self.columns: list[dict[str, Any]] = [
            {"name": "id", "type": "int8", "typmod": -1, "nullable": False},
            {"name": "key", "type": "uuid", "typmod": -1, "nullable": True},
        ]
        self.rows: list[dict[str, Any]] = [{"id": 1, "key": "3f2a"}]
        self.failures: dict[str, BaseException] = {}
        self.statements: list[tuple[str, list[str | None] | None]] = []
        self.autocommit = False
        self.cursor_factory: Any = None
        self.closed = False

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        cursor = SimpleNamespace(description=None)

        def execute(
            text: str, values: list[str | None] | None = None, prepare: bool = True
        ) -> None:
            self.statements.append((text, values))
            for word, failure in self.failures.items():
                if word in text:
                    raise failure
            if "server_version_num" in text:
                rows: list[dict[str, Any]] = [self.info]
            elif "pg_catalog.pg_attribute" in text:
                rows = self.columns
            elif text.startswith("SELECT"):
                rows = self.rows
            else:
                rows = []
            cursor.description = (
                [SimpleNamespace(name=name) for name in rows[0]] if rows else None
            )
            cursor.fetchall = lambda: [tuple(row.values()) for row in rows]

        cursor.execute = execute
        yield cursor

    def close(self) -> None:
        self.closed = True

    def ran(self, word: str) -> list[str]:
        return [text for text, _ in self.statements if word in text]


@pytest.fixture
def server() -> FakePostgres:
    return FakePostgres()


def table(server: FakePostgres, **kwargs: Any) -> Any:
    return PostgreSQL(connect=lambda: server).table("orders", **kwargs)


class TestOpenTable:
    def test_locks_before_the_snapshot_and_reads_in_one_transaction(
        self, server: FakePostgres
    ) -> None:
        with table(server, order_by=["id"]).open_sql() as relation:
            assert relation.schema.names == ["id", "key"]
            assert relation.order == ("id",)
            assert relation.source.text == (
                '(SELECT "id", "key"::text AS "key" FROM "public"."orders") '
                "AS _quollara_rows"
            )
        texts = [text for text, _ in server.statements]
        begin = next(i for i, t in enumerate(texts) if t.startswith("BEGIN"))
        lock = next(i for i, t in enumerate(texts) if t.startswith("LOCK TABLE"))
        catalog = next(i for i, t in enumerate(texts) if "pg_attribute" in t)
        assert begin < lock < catalog
        assert "REPEATABLE READ READ ONLY" in texts[begin]
        assert texts[-1] == "ROLLBACK"
        assert server.autocommit is True
        assert server.cursor_factory is psycopg.RawCursor
        assert server.closed

    def test_binds_names_as_parameters(self, server: FakePostgres) -> None:
        with table(server, schema="Sales").open_sql():
            pass

        (catalog,) = [
            (text, values)
            for text, values in server.statements
            if "pg_attribute" in text
        ]
        assert "n.nspname = $1 AND c.relname = $2" in catalog[0]
        assert catalog[1] == ["Sales", "orders"]

    def test_records_the_read(self, server: FakePostgres) -> None:
        with table(server).open_sql() as relation:
            snapshot = relation.snapshot

        assert snapshot.name == "postgres://sales/public/orders"
        assert snapshot.kind is SourceKind.TABLE
        assert snapshot.consistency is Consistency.TRANSACTION
        assert snapshot.engine_version == "17.12"
        assert snapshot.data_as_of is None

    def test_a_where_reads_only_its_rows(self, server: FakePostgres) -> None:
        def where(schema: pa.Schema) -> SqlQuery:
            parameter = SqlParameter("w0", 1, pa.int64())
            return SqlQuery('"id" > CAST(\x01w0\x01 AS bigint)', (parameter,))

        with table(server).open_sql(where) as relation:
            assert relation.source.text.endswith(
                'WHERE "id" > CAST(\x01w0\x01 AS bigint)) AS _quollara_rows'
            )
            relation.query(
                SqlQuery(
                    f"SELECT * FROM {relation.source.text}", relation.source.parameters
                )
            )

        (text, values) = next(
            (t, v) for t, v in server.statements if t.startswith("SELECT * FROM (")
        )
        assert '"id" > CAST($1 AS bigint)' in text
        assert values == ["1"]

    @pytest.mark.parametrize("state", ["42P01", "3F000"])
    def test_a_table_not_there_is_not_found(
        self, server: FakePostgres, state: str
    ) -> None:
        server.failures["LOCK TABLE"] = _Failed(state)

        with (
            pytest.raises(DatasetNotFoundError, match=r"no table public\.orders"),
            table(server).open_sql(),
        ):
            pass
        assert server.closed

    def test_a_relation_without_columns_is_not_found(
        self, server: FakePostgres
    ) -> None:
        server.columns = []

        with (
            pytest.raises(DatasetNotFoundError, match="no table or view"),
            table(server).open_sql(),
        ):
            pass

    @pytest.mark.parametrize(
        ("info", "message"),
        [
            ({"version": 150008}, "PostgreSQL 16 or newer"),
            ({"encoding": "SQL_ASCII"}, "encoding is SQL_ASCII"),
        ],
    )
    def test_refuses_a_server_it_cannot_read_exactly(
        self, server: FakePostgres, info: dict[str, Any], message: str
    ) -> None:
        server.info.update(info)

        with (
            pytest.raises(SourceError, match=message) as refused,
            table(server).open_sql(),
        ):
            pass
        assert refused.value.error_type is ErrorType.NOT_SUPPORTED

    def test_order_by_must_name_columns(self, server: FakePostgres) -> None:
        with (
            pytest.raises(SourceError, match="order_by columns not found"),
            table(server, order_by=["missing"]).open_sql(),
        ):
            pass

    def test_a_connection_that_fails_is_typed(self) -> None:
        def connect() -> Any:
            raise psycopg.OperationalError("password authentication failed")

        with (
            pytest.raises(SourceError) as failed,
            PostgreSQL(connect=connect).table("orders").open_sql(),
        ):
            pass
        assert failed.value.error_type is ErrorType.PERMISSION_DENIED


class TestRelation:
    def test_a_rejected_query_fails_only_itself(self, server: FakePostgres) -> None:
        with table(server).open_sql() as relation:
            server.failures["SELECT 1/0"] = _Failed("22012")

            with pytest.raises(SqlQueryError, match="PostgreSQL reported 22012"):
                relation.query(SqlQuery("SELECT 1/0"))
            del server.failures["SELECT 1/0"]
            rows = relation.query(SqlQuery("SELECT * FROM t"))

        assert rows == [{"id": 1, "key": "3f2a"}]
        assert server.ran("ROLLBACK TO SAVEPOINT quollara_query") != []

    def test_a_lost_transaction_ends_the_read(self, server: FakePostgres) -> None:
        with table(server).open_sql() as relation:
            server.failures["SELECT 1/0"] = _Failed("22012")
            server.failures["ROLLBACK TO SAVEPOINT"] = _Failed("25P02")

            with pytest.raises(ExecutionError, match="ended the run's transaction"):
                relation.query(SqlQuery("SELECT 1/0"))
            with pytest.raises(ExecutionError, match="released"):
                relation.query(SqlQuery("SELECT * FROM t"))
            del server.failures["ROLLBACK TO SAVEPOINT"]

    def test_a_service_failure_is_not_one_querys(self, server: FakePostgres) -> None:
        with table(server).open_sql() as relation:
            server.failures["SELECT"] = _Failed("57014")

            with pytest.raises(ExecutionError) as failed:
                relation.query(SqlQuery("SELECT * FROM t"))

        assert not isinstance(failed.value, SqlQueryError)
        assert failed.value.error_type is ErrorType.TIMED_OUT

    def test_fetches_rows_with_their_declared_types(self, server: FakePostgres) -> None:
        server.rows = [{"id": 1, "key": None, "_flag": 1}]

        with table(server).open_sql() as relation:
            fetched = relation.fetch(SqlQuery("SELECT * FROM t"))

        assert fetched.schema.field("id").type == pa.int64()
        assert fetched.schema.field("key").type == pa.string()
        assert fetched.column("_flag").type == pa.int64()

    def test_fetches_json_as_its_text(self, server: FakePostgres) -> None:
        server.columns.append(
            {"name": "doc", "type": "jsonb", "typmod": -1, "nullable": True}
        )
        server.rows = [{"id": 1, "key": None, "doc": '{"a": 1}', "_flag": 1}]

        with table(server).open_sql() as relation:
            source = relation.source.text
            fetched = relation.fetch(SqlQuery("SELECT * FROM t"))

        assert '"doc"::text AS "doc"' in source
        assert fetched.schema.field("doc").type == pa.json_()
        assert fetched.column("doc").to_pylist() == ['{"a": 1}']

    def test_leaves_out_a_column_it_cannot_read(self, server: FakePostgres) -> None:
        server.columns.append(
            {"name": "tags", "type": "_int4", "typmod": -1, "nullable": True}
        )
        # The failing rows' query selects only the columns it can read.
        server.rows = [{"id": 1, "key": None, "_flag": 1}]

        with table(server).open_sql() as relation:
            fetched = relation.fetch(SqlQuery("SELECT * FROM t"))

        assert fetched.column_names == ["id", "key", "_flag"]

    def test_is_released_after_the_read(self, server: FakePostgres) -> None:
        with table(server).open_sql() as relation:
            pass

        with pytest.raises(ExecutionError, match="released"):
            relation.query(SqlQuery("SELECT 1"))


class TestText:
    @pytest.mark.parametrize(
        ("value", "text"),
        [
            (None, None),
            (True, "true"),
            (7, "7"),
            (math.nan, "NaN"),
            (math.inf, "Infinity"),
            (-math.inf, "-Infinity"),
            (0.1, "0.1"),
            (Decimal("1E+3"), "1000"),
            (date(2026, 11, 12), "2026-11-12"),
            (datetime(2026, 11, 12, 5, tzinfo=UTC), "2026-11-12T05:00:00+00:00"),
            (time(5, 41, 9, 1), "05:41:09.000001"),
            ("é", "é"),
        ],
    )
    def test_sends_each_literal_as_exact_text(self, value: object, text: str) -> None:
        assert _text(value) == text


class TestFailure:
    @pytest.mark.parametrize(
        ("state", "error_type", "said"),
        [
            ("42P01", ErrorType.NOT_FOUND, "could not find the table"),
            ("42501", ErrorType.PERMISSION_DENIED, "denied the read"),
            ("28P01", ErrorType.PERMISSION_DENIED, "refused the password"),
            ("57014", ErrorType.TIMED_OUT, "stopped the query at the time limit"),
            ("08006", ErrorType.UNAVAILABLE, "lost the connection"),
            ("53200", ErrorType.LIMIT_EXCEEDED, "ran out of resources"),
        ],
    )
    def test_says_what_a_state_means(
        self, state: str, error_type: ErrorType, said: str
    ) -> None:
        error = _failure(_Failed(state), SourceError)

        assert isinstance(error, SourceError)
        assert error.error_type is error_type
        assert error.engine_code == state
        assert said in str(error)
        assert "quote the data" not in str(error)

    def test_an_unknown_state_is_named(self) -> None:
        error = _failure(_Failed("XX000"))

        assert isinstance(error, ExecutionError)
        assert str(error) == "PostgreSQL reported XX000"

    @pytest.mark.parametrize(
        ("said", "error_type"),
        [
            (
                'FATAL:  password authentication failed for user "checks"',
                ErrorType.PERMISSION_DENIED,
            ),
            ("connection timeout expired", ErrorType.TIMED_OUT),
            ("Connection refused", ErrorType.UNAVAILABLE),
        ],
    )
    def test_a_failed_connection_is_typed_by_the_servers_fixed_words(
        self, said: str, error_type: ErrorType
    ) -> None:
        error = _failure(psycopg.OperationalError(said), SourceError)

        assert error.error_type is error_type
        assert "checks" not in str(error)
