from datetime import date, datetime, time
from typing import Any
from unittest.mock import Mock, create_autospec

import mssql_python
import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.errors import ExecutionError, SourceError
from quollara.core.sql import SqlParameter, SqlQuery, SqlQueryError
from quollara.sources.sqlserver import SQLServer


@pytest.fixture
def mock_connection(monkeypatch: pytest.MonkeyPatch) -> Any:
    connection = create_autospec(mssql_python.Connection, instance=True)
    cursor = create_autospec(mssql_python.Cursor, instance=True)
    connection.cursor.return_value = cursor
    connection.catalog = [
        dict(name="n", type="bigint", precision=19, scale=0, nullable=True)
    ]
    connection.info = dict(db="test", version=16, isolation=1, compatibility=160)
    connection.metadata_changed = False
    connection.query_error = None
    connection.invalid_unicode = 0
    connection.transaction = 1
    connection.calls = []

    def execute(sql: str, parameters: tuple[bytes, ...] = ()) -> None:
        connection.calls.append((sql, parameters))
        rows: list[dict[str, Any]] = []
        if "SERVERPROPERTY" in sql:
            rows = [connection.info]
        elif "sys.columns" in sql:
            rows = connection.catalog
            if (
                connection.metadata_changed
                and sum("sys.columns" in q for q, _ in connection.calls) > 1
            ):
                rows = [
                    dict(
                        name="changed", type="int", precision=10, scale=0, nullable=True
                    )
                ]
        elif "CONVERT(varbinary(max)" in sql:
            rows = [{"c0": connection.invalid_unicode}]
        elif "XACT_STATE()" in sql:
            rows = [{"s": connection.transaction}]
        elif sql.endswith("SELECT test"):
            if connection.query_error:
                raise connection.query_error
            rows = [{"n": None}]
        cursor.description = [(name,) for name in rows[0]] if rows else None
        cursor.fetchall.return_value = [tuple(r.values()) for r in rows]

    cursor.execute.side_effect = execute
    monkeypatch.setattr(
        mssql_python,
        "connect",
        create_autospec(mssql_python.connect, return_value=connection),
    )
    return connection


class TestOpenTable:
    def test_snapshot_lifetime_declared_schema_and_exact_parameters(
        self, mock_connection: Any
    ) -> None:
        source = SQLServer(connection_string="sensitive")
        with source.table("a]b").open_sql() as relation:
            assert relation.schema == pa.schema([("n", pa.int64())])
            assert relation.snapshot.source == "sqlserver://test/dbo/a]b"
            assert relation.query(SqlQuery("SELECT test")) == [{"n": None}]
            values: list[ir.LiteralValue] = [
                True,
                date(2024, 1, 1),
                datetime(2024, 1, 1, 12),
                time(12),
                "😀\x00 ",
            ]
            for value in values:
                relation.query(
                    SqlQuery(
                        "SELECT test",
                        (SqlParameter("x", value, pa.scalar(value).type),),
                    )
                )
            assert mock_connection.calls[-1][1] == ("😀\x00 ".encode("utf-16-le"),)
        mock_connection.close.assert_called_once()
        with pytest.raises(ExecutionError, match="released"):
            relation.query(SqlQuery("SELECT test"))

    def test_reads_the_table_itself_inside_one_held_snapshot(
        self, mock_connection: Any
    ) -> None:
        with SQLServer(connection_string="x").table("a]b").open_sql() as relation:
            assert relation.source.text == "[dbo].[a]]b]"
            relation.query(SqlQuery("SELECT test"))
            started = [q for q, _ in mock_connection.calls if "BEGIN TRANSACTION" in q]
            assert len(started) == 1
            assert not any(
                "COMMIT" in q or "ROLLBACK" in q for q, _ in mock_connection.calls
            )
        statements = [q for q, _ in mock_connection.calls]
        assert not any("INTO" in q for q in statements)
        assert statements[-1] == "IF @@TRANCOUNT > 0 ROLLBACK"

    def test_a_condition_selects_the_rows_scanned_and_read(
        self, mock_connection: Any
    ) -> None:
        mock_connection.catalog = [
            dict(name="n", type="bigint", precision=19, scale=0, nullable=True),
            dict(name="s", type="nvarchar", precision=-1, scale=0, nullable=True),
        ]
        above = SqlParameter("w0", 2, pa.int64())

        def where(schema: pa.Schema) -> SqlQuery:
            assert schema.names == ["n", "s"]
            return SqlQuery("([n] > CAST(@_quollara_w0 AS bigint))", (above,))

        rows = (
            "(SELECT * FROM [dbo].[t] WHERE ([n] > CAST(@_quollara_w0 AS bigint))) "
            "AS _quollara_rows"
        )
        source = SQLServer(connection_string="x").table("t")
        with source.open_sql(where) as relation:
            assert (relation.source.text, relation.source.parameters) == (
                rows,
                (above,),
            )
        scans = [c for c in mock_connection.calls if "CONVERT(varbinary(max)" in c[0]]
        assert len(scans) == 1
        sql, values = scans[0]
        assert sql.startswith("DECLARE @_quollara_w0 nvarchar(max)")
        assert sql.endswith(f"FROM {rows}")
        assert values == ("2".encode("utf-16-le"),)

    def test_a_condition_that_cannot_be_made_keeps_its_message(
        self, mock_connection: Any
    ) -> None:
        message = "where=: column 'day' not found"

        def where(schema: pa.Schema) -> SqlQuery:
            raise SourceError(message)

        source = SQLServer(connect=lambda: mock_connection).table("t")
        with pytest.raises(SourceError) as excinfo, source.open_sql(where):
            pytest.fail("a read without its condition must not open")

        assert str(excinfo.value) == message
        assert mock_connection.calls[-1][0] == "IF @@TRANCOUNT > 0 ROLLBACK"
        mock_connection.close.assert_called_once()

    def test_an_error_that_ends_the_snapshot_fails_the_read(
        self, mock_connection: Any
    ) -> None:
        with SQLServer(connection_string="x").table("x").open_sql() as relation:
            mock_connection.query_error = mssql_python.DataError("cast", "sensitive")
            mock_connection.transaction = 0
            with pytest.raises(ExecutionError, match="ended the run's snapshot"):
                relation.query(SqlQuery("SELECT test"))
            mock_connection.query_error = None
            with pytest.raises(ExecutionError, match="released"):
                relation.query(SqlQuery("SELECT test"))

    @pytest.mark.parametrize(
        ("change", "reason"),
        [
            ("version", "2019 or 2022"),
            ("isolation", "ALLOW_SNAPSHOT_ISOLATION"),
            ("missing", "table not found"),
            ("order", "order_by"),
            ("metadata", "metadata changed"),
        ],
    )
    def test_acquisition_failures_release_the_connection(
        self, mock_connection: Any, change: str, reason: str
    ) -> None:
        if change in ("version", "isolation"):
            mock_connection.info[change] = 0
        if change == "missing":
            mock_connection.catalog = []
        if change == "metadata":
            mock_connection.metadata_changed = True
        source = SQLServer(connect=lambda: mock_connection).table(
            "x", order_by=["unknown"] if change == "order" else []
        )
        with pytest.raises(SourceError, match=reason), source.open_sql():
            pytest.fail("acquisition must fail")
        mock_connection.close.assert_called_once()

    def test_connection_failure_does_not_expose_secrets(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_connect = Mock(side_effect=RuntimeError("password=secret"))
        monkeypatch.setattr(mssql_python, "connect", mock_connect)
        with (
            pytest.raises(SourceError) as error,
            SQLServer(connection_string="secret").table("x").open_sql(),
        ):
            pytest.fail("connection must fail")
        assert "secret" not in str(error.value)

    @pytest.mark.parametrize(
        ("error", "fatal"),
        [
            (mssql_python.ProgrammingError("syntax", "sensitive"), False),
            (mssql_python.DataError("range", "sensitive"), False),
            (mssql_python.OperationalError("lost", "sensitive"), True),
        ],
    )
    def test_query_failures_are_classified_without_sensitive_diagnostics(
        self, mock_connection: Any, error: Exception, fatal: bool
    ) -> None:
        with SQLServer(connection_string="x").table("x").open_sql() as relation:
            mock_connection.query_error = error
            with pytest.raises(ExecutionError if fatal else SqlQueryError) as caught:
                relation.query(SqlQuery("SELECT test"))
            assert "sensitive" not in str(caught.value)

    def test_fetch_uses_declared_types_for_all_null_values(
        self, mock_connection: Any
    ) -> None:
        with SQLServer(connection_string="x").table("x").open_sql() as relation:
            assert relation.fetch(SqlQuery("SELECT test")).schema == pa.schema(
                [("n", pa.int64())]
            )

    @pytest.mark.parametrize("invalid", [False, True])
    def test_lossy_columns_cannot_be_exported(
        self, mock_connection: Any, invalid: bool
    ) -> None:
        mock_connection.catalog = [
            dict(
                name="x",
                type="nvarchar" if invalid else "xml",
                precision=0,
                scale=0,
                nullable=True,
            )
        ]
        mock_connection.invalid_unicode = 1
        with (
            SQLServer(connection_string="x").table("x").open_sql() as relation,
            pytest.raises(ExecutionError, match="cannot export"),
        ):
            relation.fetch(SqlQuery("SELECT test"))

    def test_release_failure_does_not_mask_an_existing_failure(
        self, mock_connection: Any
    ) -> None:
        source = SQLServer(connection_string="x").table("x")
        mock_connection.close.side_effect = RuntimeError("release")
        with (
            pytest.raises(ExecutionError, match="could not end the read's transaction"),
            source.open_sql(),
        ):
            pass
        with pytest.raises(ValueError, match="original"), source.open_sql():
            raise ValueError("original")
