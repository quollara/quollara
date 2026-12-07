from datetime import date, datetime, time
from typing import Any
from unittest.mock import Mock, create_autospec

import mssql_python
import pyarrow as pa
import pytest
from mssql_python.exceptions import sqlstate_to_exception

from quollara.core import ir
from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    SourceError,
    engine_code_of,
    error_type_of,
    helps_of,
)
from quollara.core.result import Consistency, SourceKind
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
    connection.info = dict(
        db="test",
        version=16,
        engine_version="16.0.4305.5",
        isolation=1,
        compatibility=160,
    )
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
            assert relation.snapshot.name == "sqlserver://test/dbo/a]b"
            snapshot = relation.snapshot
            assert snapshot.kind is SourceKind.TABLE
            assert snapshot.data_as_of is None
            assert snapshot.consistency is Consistency.TRANSACTION
            assert snapshot.engine_version == "16.0.4305.5"
            assert snapshot.fingerprint_kind is None
            assert snapshot.fingerprint is None
            assert snapshot.fingerprint_covers is None
            assert snapshot.details == {
                "ordering": "run-local arbitrary order",
                "compatibility_level": "160",
            }
            assert any(
                "SERVERPROPERTY('ProductVersion')" in sql
                for sql, _ in mock_connection.calls
            )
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
        ("change", "reason", "error_type"),
        [
            ("version", "2019 or 2022", ErrorType.NOT_SUPPORTED),
            ("isolation", "does not allow SNAPSHOT", ErrorType.NOT_SUPPORTED),
            ("missing", "table not found", ErrorType.NOT_FOUND),
            ("order", "order_by", ErrorType.NOT_FOUND),
            ("metadata", "metadata changed", ErrorType.UNAVAILABLE),
        ],
    )
    def test_acquisition_failures_release_the_connection(
        self, mock_connection: Any, change: str, reason: str, error_type: ErrorType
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
        with pytest.raises(SourceError, match=reason) as excinfo, source.open_sql():
            pytest.fail("acquisition must fail")
        mock_connection.close.assert_called_once()
        assert excinfo.value.error_type == error_type
        # Only a table that is not there is told apart, for a delivery.
        assert isinstance(excinfo.value, DatasetNotFoundError) is (change == "missing")
        if change == "isolation":
            assert excinfo.value.helps == (
                "Enable ALLOW_SNAPSHOT_ISOLATION on the database."
            )

    def test_a_refused_login_says_what_to_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refused = sqlstate_to_exception("28000", "Login failed for user 'secret'.")
        monkeypatch.setattr(mssql_python, "connect", Mock(side_effect=refused))
        with (
            pytest.raises(SourceError) as excinfo,
            SQLServer(connection_string="secret").table("x").open_sql(),
        ):
            pytest.fail("connection must fail")

        error = excinfo.value
        assert str(error) == "SQL Server refused the login (28000)"
        assert (error_type_of(error), engine_code_of(error), helps_of(error)) == (
            ErrorType.PERMISSION_DENIED,
            "28000",
            "Check the login, its password and the database name.",
        )

    def test_an_untrusted_certificate_says_what_to_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # As the driver raises it for a server with a self-signed certificate.
        untrusted = mssql_python.OperationalError(
            "Client unable to establish connection",
            "[Microsoft][ODBC Driver 18 for SQL Server]SSL Provider: "
            "[error:0A000086:SSL routines::"
            "certificate verify failed:self-signed certificate]",
        )
        monkeypatch.setattr(mssql_python, "connect", Mock(side_effect=untrusted))
        with (
            pytest.raises(SourceError) as excinfo,
            SQLServer(connection_string="secret").table("x").open_sql(),
        ):
            pytest.fail("connection must fail")

        error = excinfo.value
        assert str(error) == (
            "SQL Server presented a certificate that is not trusted (08001)"
        )
        assert (error_type_of(error), engine_code_of(error), helps_of(error)) == (
            ErrorType.PERMISSION_DENIED,
            "08001",
            "Check the server's certificate and the server name you connect to. "
            "Set TrustServerCertificate=yes only for a test server.",
        )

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

    @pytest.mark.parametrize(
        ("state", "message", "error_type"),
        [
            (
                "28000",
                "SQL Server refused the login (28000)",
                ErrorType.PERMISSION_DENIED,
            ),
            ("08001", "SQL Server could not be reached (08001)", ErrorType.UNAVAILABLE),
            (
                "08004",
                "SQL Server refused the connection (08004)",
                ErrorType.UNAVAILABLE,
            ),
            ("08S01", "SQL Server lost the connection (08S01)", ErrorType.UNAVAILABLE),
            ("08007", "SQL Server lost the connection (08007)", ErrorType.UNAVAILABLE),
            (
                "HYT00",
                "SQL Server stopped waiting at the timeout (HYT00)",
                ErrorType.TIMED_OUT,
            ),
            (
                "HYT01",
                "SQL Server did not connect within the timeout (HYT01)",
                ErrorType.TIMED_OUT,
            ),
            (
                "40001",
                "SQL Server ended the read in a conflict with another session (40001)",
                ErrorType.UNAVAILABLE,
            ),
            ("HY000", "SQL Server reported HY000", None),
        ],
    )
    def test_a_failed_query_is_typed_by_its_sqlstate(
        self, mock_connection: Any, state: str, message: str, error_type: Any
    ) -> None:
        # The driver keeps only the state's class and description; the state
        # is told from them, through the driver's own table.
        with SQLServer(connection_string="x").table("x").open_sql() as relation:
            mock_connection.query_error = sqlstate_to_exception(state, "sensitive")
            with pytest.raises(ExecutionError) as excinfo:
                relation.query(SqlQuery("SELECT test"))

        error = excinfo.value
        assert str(error) == message
        assert (error.error_type, error.engine_code) == (error_type, state)

    @pytest.mark.parametrize(
        ("state", "message", "error_type"),
        [
            (
                "42S02",
                "SQL Server could not find the table (42S02)",
                ErrorType.NOT_FOUND,
            ),
            (
                "42S22",
                "SQL Server could not find a column (42S22)",
                ErrorType.NOT_FOUND,
            ),
            (
                "42000",
                "SQL Server denied the query, for a missing permission or SQL it "
                "cannot run (42000)",
                None,
            ),
            ("22003", "SQL Server reported 22003", None),
            ("22012", "SQL Server reported 22012", None),
            ("22018", "SQL Server reported 22018", None),
        ],
    )
    def test_a_rejected_expression_is_typed_by_its_sqlstate(
        self,
        mock_connection: Any,
        state: str,
        message: str,
        error_type: ErrorType | None,
    ) -> None:
        with SQLServer(connection_string="x").table("x").open_sql() as relation:
            mock_connection.query_error = sqlstate_to_exception(state, "sensitive")
            with pytest.raises(SqlQueryError) as excinfo:
                relation.query(SqlQuery("SELECT test"))

        # Worded and typed as SQL Server's run errors are; it fails only its
        # checks.
        error = excinfo.value
        assert str(error) == message
        assert (error.error_type, error.engine_code) == (error_type, state)

    def test_fetch_uses_declared_types_for_all_null_values(
        self, mock_connection: Any
    ) -> None:
        with SQLServer(connection_string="x").table("x").open_sql() as relation:
            assert relation.fetch(SqlQuery("SELECT test")).schema == pa.schema(
                [("n", pa.int64())]
            )

    def test_columns_of_unsupported_types_are_left_out_of_a_transfer(
        self, mock_connection: Any
    ) -> None:
        mock_connection.catalog = [
            dict(name="x", type="xml", precision=0, scale=0, nullable=True)
        ]
        with SQLServer(connection_string="x").table("x").open_sql() as relation:
            fetched = relation.fetch(SqlQuery("SELECT test"))

        assert "x" not in fetched.column_names

    def test_text_that_is_not_unicode_is_invalid_and_read_as_missing(
        self, mock_connection: Any
    ) -> None:
        mock_connection.catalog = [
            dict(name="x", type="nvarchar", precision=0, scale=0, nullable=True)
        ]
        mock_connection.invalid_unicode = 1

        with SQLServer(connection_string="x").table("x").open_sql() as relation:
            [(name, invalid)] = relation.invalid_values.items()
            source = relation.source.text

        # The driver cannot decode such text, so no query returns it: the
        # read has it missing, and a flag beside it says where it was.
        assert (name, invalid.values.expected) == ("x", "valid Unicode")
        assert invalid.condition == "([_invalid_1] = 1)"
        assert "THEN NULL ELSE [x] END AS [x]" in source
        assert "AS [_invalid_1]" in source

    def test_text_that_is_valid_unicode_is_read_as_it_is(
        self, mock_connection: Any
    ) -> None:
        mock_connection.catalog = [
            dict(name="x", type="nvarchar", precision=0, scale=0, nullable=True)
        ]

        with SQLServer(connection_string="x").table("x").open_sql() as relation:
            assert relation.invalid_values == {}
            assert "_invalid_1" not in relation.source.text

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
