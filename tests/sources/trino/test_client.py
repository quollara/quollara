import sys
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from unittest.mock import create_autospec

import pyarrow as pa
import pytest
from trino.dbapi import Connection, Cursor
from trino.exceptions import (
    Http503Error,
    Http504Error,
    HttpError,
    TrinoAuthError,
    TrinoConnectionError,
    TrinoDataError,
    TrinoQueryError,
    TrinoUserError,
)
from trino.transaction import IsolationLevel

from quollara.core import engine_jobs
from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    SourceError,
    details_of,
    engine_code_of,
    error_type_of,
)
from quollara.core.result import (
    Consistency,
    FingerprintCovers,
    FingerprintKind,
    SourceKind,
    Step,
)
from quollara.core.sql import SqlParameter, SqlQuery, SqlQueryError
from quollara.sources.trino import Trino


@pytest.fixture
def mock_connection() -> Any:
    connection = create_autospec(Connection, instance=True)
    cursor = create_autospec(Cursor, instance=True)
    connection.cursor.return_value = cursor
    cursor.query_id = None
    connection.isolation_level = IsolationLevel.AUTOCOMMIT
    connection.columns = [("n", "bigint")]
    connection.changed = False
    connection.lossy = False
    connection.query_error = None
    connection.describe_error = None
    connection.drop_error = None
    connection.create_error = None
    connection.calls = []
    connection.download = [[None]]
    connection.connector = "memory"
    connection.table_type = "BASE TABLE"
    connection.version = 42

    connection.unreachable = False
    connection.query_ids = []

    def execute(sql: str, params: list[Any] | None = None) -> None:
        connection.calls.append((sql, params))
        # Each query has a new cursor, which Trino names once it accepts it.
        cursor.query_id = None
        if connection.unreachable:
            raise TrinoConnectionError("secret")
        cursor.query_id = f"20261030_000000_{len(connection.calls):05d}_test"
        connection.query_ids.append(cursor.query_id)
        columns, rows = [], []
        if sql == "SELECT version()":
            columns, rows = [("version", "varchar")], [["484"]]
        elif sql.startswith("SELECT *"):
            if connection.describe_error and "_quollara_read_" not in sql:
                raise connection.describe_error
            columns = list(connection.columns)
            if "_quollara_read_" in sql:
                if connection.lossy:
                    columns[-1] = ("n", "double")
            elif (
                connection.changed
                and sum(s.startswith("SELECT *") for s, _ in connection.calls) > 1
            ):
                columns = [("changed", "bigint")]
        elif "system.metadata.catalogs" in sql:
            columns, rows = [("connector_name", "varchar")], [[connection.connector]]
        elif "information_schema.tables" in sql:
            columns, rows = [("table_type", "varchar")], [[connection.table_type]]
        elif "$snapshots" in sql or "$history" in sql:
            columns, rows = [("version", "bigint")], [[connection.version]]
        elif sql.startswith("CREATE TABLE") and connection.create_error:
            raise connection.create_error
        elif sql.startswith("DROP TABLE") and connection.drop_error:
            raise connection.drop_error
        elif sql.startswith("SELECT test"):
            if connection.query_error:
                raise connection.query_error
            columns, rows = connection.columns, connection.download
        cursor.description = columns
        cursor.fetchall.return_value = rows

    cursor.execute.side_effect = execute
    return connection


def _source(connection: Any) -> Trino:
    return Trino(
        connect=lambda: connection, working_catalog="memory", working_schema="work"
    )


class TestOpenTable:
    @pytest.mark.parametrize(
        ("name", "missing"),
        [
            ("TABLE_NOT_FOUND", True),
            ("SCHEMA_NOT_FOUND", True),
            ("CATALOG_NOT_FOUND", True),
            ("PERMISSION_DENIED", False),
        ],
    )
    def test_a_table_not_there_is_told_from_other_failures(
        self, mock_connection: Any, name: str, missing: bool
    ) -> None:
        mock_connection.describe_error = TrinoUserError(
            {"errorName": name, "errorType": "USER_ERROR", "message": "secret"}
        )
        source = _source(mock_connection).table("x", catalog="c", schema="s")

        with pytest.raises(SourceError) as excinfo, source.open_sql():
            pytest.fail("acquisition must fail")

        assert isinstance(excinfo.value, DatasetNotFoundError) is missing
        assert str(excinfo.value) == f"Trino reported {name}"
        assert "secret" not in str(excinfo.value)

    def test_holds_declared_schema_and_releases_only_its_working_table(
        self, mock_connection: Any
    ) -> None:
        dataset = _source(mock_connection).table('a"b', catalog="c", schema="s")
        with dataset.open_sql() as relation:
            assert relation.schema.field("n").type == pa.int64()
            assert relation.snapshot.name == 'trino://c/s/a"b'
            snapshot = relation.snapshot
            assert snapshot.engine_version == "484"
            assert snapshot.kind is SourceKind.TABLE
            assert snapshot.consistency is Consistency.WORKING_COPY
            assert snapshot.data_as_of is not None
            assert snapshot.taken_at is not None
            assert snapshot.data_as_of <= snapshot.taken_at
            assert snapshot.fingerprint_kind is None
            assert snapshot.fingerprint is None
            assert snapshot.fingerprint_covers is None
            assert set(snapshot.details) == {"ordering", "working_table"}
            assert relation.query(SqlQuery("SELECT test")) == [{"n": None}]
            held = relation.snapshot.details["working_table"]
            assert relation.source.text.endswith(held.split(".")[-1] + '"')
            copy = next(q for q, _ in mock_connection.calls if q.startswith("CREATE"))
            assert "row_number" not in copy
        assert held.split(".")[-1] in mock_connection.calls[-1][0]
        assert mock_connection.calls[-1][0].startswith("DROP TABLE IF EXISTS")
        assert any('"a""b"' in sql for sql, _ in mock_connection.calls)
        mock_connection.close.assert_called_once()
        with pytest.raises(ExecutionError, match="released"):
            relation.query(SqlQuery("SELECT test"))

    @pytest.mark.parametrize(
        ("connector", "history"),
        [("iceberg", "$snapshots"), ("delta_lake", "$history")],
    )
    def test_versioned_tables_are_read_in_place_at_one_version(
        self, mock_connection: Any, connector: str, history: str
    ) -> None:
        mock_connection.connector = connector
        source = Trino(connect=lambda: mock_connection)
        with source.table("t", catalog="c", schema="s").open_sql() as relation:
            assert relation.source.text == '"c"."s"."t" FOR VERSION AS OF 42'
            snapshot = relation.snapshot
            assert snapshot.consistency is Consistency.TABLE_VERSION
            assert snapshot.fingerprint == "42"
            assert snapshot.fingerprint_kind is (
                FingerprintKind.ICEBERG_SNAPSHOT
                if connector == "iceberg"
                else FingerprintKind.DELTA_VERSION
            )
            assert snapshot.fingerprint_covers is FingerprintCovers.TABLE
            assert snapshot.data_as_of is not None
            assert snapshot.taken_at is not None
            assert snapshot.data_as_of <= snapshot.taken_at
            assert snapshot.details == {"ordering": "run-local arbitrary order"}
        statements = [q for q, _ in mock_connection.calls]
        assert sum(history in q for q in statements) == 1
        assert not any(q.startswith(("CREATE", "DROP")) for q in statements)

    def test_a_condition_selects_the_rows_of_a_pinned_version(
        self, mock_connection: Any
    ) -> None:
        mock_connection.connector = "iceberg"
        above = SqlParameter("w0", 2, pa.int64())
        source = Trino(connect=lambda: mock_connection)
        table = source.table("t", catalog="c", schema="s")

        with table.open_sql(lambda schema: SqlQuery('"n" > :w0', (above,))) as rel:
            assert rel.source.text == (
                '(SELECT * FROM "c"."s"."t" FOR VERSION AS OF 42 WHERE "n" > :w0)'
            )
            assert rel.source.parameters == (above,)

        assert not any(q.startswith("CREATE") for q, _ in mock_connection.calls)

    def test_a_condition_selects_the_rows_of_a_working_copy(
        self, mock_connection: Any
    ) -> None:
        above = SqlParameter("w0", 2, pa.int64())
        table = _source(mock_connection).table("t", catalog="c", schema="s")

        with table.open_sql(lambda schema: SqlQuery('"n" > :w0', (above,))) as rel:
            held = rel.snapshot.details["working_table"].split(".")[-1]
            assert rel.source.text == f'"memory"."work"."{held}"'
            assert rel.source.parameters == ()

        copy = next(c for c in mock_connection.calls if c[0].startswith("CREATE"))
        assert copy == (
            f'CREATE TABLE "memory"."work"."{held}" AS SELECT * FROM "c"."s"."t" '
            'WHERE "n" > ?',
            [2],
        )

    def test_a_condition_that_cannot_be_made_keeps_its_message(
        self, mock_connection: Any
    ) -> None:
        message = "where=: column 'day' not found"

        def where(schema: pa.Schema) -> SqlQuery:
            raise SourceError(message)

        table = _source(mock_connection).table("t", catalog="c", schema="s")
        with pytest.raises(SourceError) as excinfo, table.open_sql(where):
            pytest.fail("a read without its condition must not open")

        assert str(excinfo.value) == message
        assert not any(q.startswith("CREATE") for q, _ in mock_connection.calls)
        mock_connection.close.assert_called_once()

    @pytest.mark.parametrize(
        ("connector", "table_type", "version"),
        [
            ("memory", "BASE TABLE", 42),
            ("iceberg", "VIEW", 42),
            ("iceberg", "BASE TABLE", None),
        ],
    )
    def test_relations_without_a_version_need_a_working_schema(
        self,
        mock_connection: Any,
        connector: str,
        table_type: str,
        version: int | None,
    ) -> None:
        mock_connection.connector = connector
        mock_connection.table_type = table_type
        mock_connection.version = version
        dataset = Trino(connect=lambda: mock_connection).table(
            "t", catalog="c", schema="s"
        )
        with (
            pytest.raises(SourceError, match="no table version to pin"),
            dataset.open_sql(),
        ):
            pytest.fail("a relation without a version cannot be read stably")

    def test_parameters_expand_each_occurrence_without_rewriting_identifiers(
        self, mock_connection: Any
    ) -> None:
        value = "'); DROP TABLE example; --"
        aware = datetime(2024, 1, 1, tzinfo=timezone(timedelta(hours=5)))
        with (
            _source(mock_connection)
            .table("x", catalog="c", schema="s")
            .open_sql() as relation
        ):
            relation.query(
                SqlQuery(
                    """SELECT test, :p, ":p", ':p', :p, :t""",
                    (
                        SqlParameter("p", value, pa.string()),
                        SqlParameter("t", aware, pa.timestamp("us", tz="UTC")),
                    ),
                )
            )
            sql, params = mock_connection.calls[-1]
        assert sql == """SELECT test, ?, ":p", ':p', ?, ?"""
        assert params == [value, value, datetime(2023, 12, 31, 19, tzinfo=UTC)]

    @pytest.mark.parametrize(
        ("change", "reason"),
        [
            ("isolation", "autocommit"),
            ("changed", "metadata changed"),
            ("lossy", "changed source column types"),
            ("order", "order_by"),
            ("create", r"Trino failed \(RuntimeError\)"),
        ],
    )
    def test_acquisition_failures_close_owned_resources(
        self, mock_connection: Any, change: str, reason: str
    ) -> None:
        if change == "isolation":
            mock_connection.isolation_level = IsolationLevel.REPEATABLE_READ
        elif change == "create":
            mock_connection.create_error = RuntimeError("secret data")
        elif change != "order":
            setattr(mock_connection, change, True)
        dataset = _source(mock_connection).table(
            "x",
            catalog="c",
            schema="s",
            order_by=["absent"] if change == "order" else [],
        )
        with pytest.raises(SourceError, match=reason) as excinfo, dataset.open_sql():
            pytest.fail("acquisition should fail")
        mock_connection.close.assert_called_once()
        if change in ("create", "changed", "lossy"):
            assert mock_connection.calls[-1][0].startswith("DROP TABLE")
        assert "secret" not in str(excinfo.value)

    def test_a_connection_factory_that_fails_is_named_by_its_class(self) -> None:
        def connect() -> Any:
            raise KeyError("TRINO_SECRET")

        dataset = Trino(connect=connect).table("x", catalog="c", schema="s")
        with pytest.raises(SourceError) as excinfo, dataset.open_sql():
            pytest.fail("a read without a connection must not open")

        assert str(excinfo.value) == "Trino failed (KeyError)"

    def test_every_query_is_the_runs_work_by_its_trino_query_id(
        self, mock_connection: Any
    ) -> None:
        dataset = _source(mock_connection).table("x", catalog="c", schema="s")

        with engine_jobs.recording("run-1") as log, dataset.open_sql() as relation:
            log.step = Step.COMPUTE
            relation.query(SqlQuery("SELECT test"))
            log.step = Step.CLEAN_UP

        sent = mock_connection.query_ids
        assert [job.job_id for job in log.jobs] == sent
        steps = [job.step for job in log.jobs]
        # Settings, version, metadata and the working copy; one check query;
        # the drop.
        assert steps == [Step.READ] * (len(sent) - 2) + [Step.COMPUTE, Step.CLEAN_UP]
        assert mock_connection.calls[-1][0].startswith("DROP TABLE")

    def test_a_query_that_fails_is_the_runs_work_too(
        self, mock_connection: Any
    ) -> None:
        mock_connection.create_error = TrinoQueryError(
            {"errorName": "EXCEEDED_TIME_LIMIT", "message": "secret"}
        )
        dataset = _source(mock_connection).table("x", catalog="c", schema="s")

        with (
            engine_jobs.recording("run-1") as log,
            pytest.raises(SourceError),
            dataset.open_sql(),
        ):
            pytest.fail("acquisition should fail")

        create = next(
            index
            for index, (sql, _) in enumerate(mock_connection.calls)
            if sql.startswith("CREATE TABLE")
        )
        assert log.jobs[create].job_id == mock_connection.query_ids[create]
        assert [job.job_id for job in log.jobs] == mock_connection.query_ids

    def test_a_query_trino_never_accepted_has_no_id(self, mock_connection: Any) -> None:
        mock_connection.unreachable = True
        dataset = _source(mock_connection).table("x", catalog="c", schema="s")

        with (
            engine_jobs.recording("run-1") as log,
            pytest.raises(SourceError),
            dataset.open_sql(),
        ):
            pytest.fail("acquisition should fail")

        assert mock_connection.calls
        assert log.jobs == ()

    def test_a_failure_while_reading_keeps_trinos_name_and_query(
        self, mock_connection: Any
    ) -> None:
        mock_connection.create_error = TrinoQueryError(
            {
                "errorName": "EXCEEDED_TIME_LIMIT",
                "errorType": "INSUFFICIENT_RESOURCES",
                "message": "secret",
            },
            query_id="20261029_0001",
        )
        dataset = _source(mock_connection).table("x", catalog="c", schema="s")

        with pytest.raises(SourceError) as excinfo, dataset.open_sql():
            pytest.fail("acquisition should fail")

        error = excinfo.value
        assert str(error) == "Trino reported EXCEEDED_TIME_LIMIT"
        assert (error_type_of(error), engine_code_of(error)) == (
            ErrorType.TIMED_OUT,
            "EXCEEDED_TIME_LIMIT",
        )
        assert details_of(error) == {"query_id": "20261029_0001"}

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (
                TrinoUserError({"errorName": "SYNTAX_ERROR", "message": "secret"}),
                SqlQueryError,
            ),
            (
                TrinoUserError({"errorName": "TABLE_NOT_FOUND", "message": "secret"}),
                ExecutionError,
            ),
            (
                TrinoUserError({"errorName": "PERMISSION_DENIED", "message": "secret"}),
                ExecutionError,
            ),
            (TrinoDataError("secret"), SqlQueryError),
            (ValueError("secret"), SqlQueryError),
            (ConnectionError("secret"), ExecutionError),
        ],
    )
    def test_classifies_failures_without_leaking_driver_diagnostics(
        self, mock_connection: Any, error: Exception, expected: type[Exception]
    ) -> None:
        with (
            _source(mock_connection)
            .table("x", catalog="c", schema="s")
            .open_sql() as relation
        ):
            mock_connection.query_error = error
            with pytest.raises(expected) as caught:
                relation.query(SqlQuery("SELECT test"))
            assert "secret" not in str(caught.value)

    @pytest.mark.parametrize("empty", [False, True])
    def test_evidence_uses_declared_types_even_without_non_null_rows(
        self, mock_connection: Any, empty: bool
    ) -> None:
        mock_connection.download = [] if empty else [[None]]
        with (
            _source(mock_connection)
            .table("x", catalog="c", schema="s")
            .open_sql() as relation
        ):
            table = relation.fetch(SqlQuery("SELECT test"))
            assert table.schema == relation.schema
            assert table["n"].to_pylist() == ([] if empty else [None])

    @pytest.mark.parametrize("boundary", ["drop", "close"])
    def test_cleanup_failure_is_reported_without_masking_existing_failure(
        self, mock_connection: Any, boundary: str
    ) -> None:
        if boundary == "drop":
            mock_connection.drop_error = RuntimeError("secret")
        else:
            mock_connection.close.side_effect = RuntimeError("secret")
        dataset = _source(mock_connection).table("x", catalog="c", schema="s")
        with (
            pytest.raises(ExecutionError, match="could not drop its working copy"),
            dataset.open_sql(),
        ):
            pass
        with pytest.raises(ValueError, match="original"), dataset.open_sql():
            raise ValueError("original")

    def test_a_client_that_fails_to_load_is_a_source_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "trino.transaction", None)
        with (
            pytest.raises(SourceError, match=r"^the Trino client failed to load: "),
            _source(None).table("x", catalog="c", schema="s").open_sql(),
        ):
            pytest.fail("dependency is absent")

    def test_cursor_cleanup_failure_is_reported_without_hiding_query_failure(
        self, mock_connection: Any
    ) -> None:
        with (
            _source(mock_connection)
            .table("x", catalog="c", schema="s")
            .open_sql() as relation
        ):
            cursor = mock_connection.cursor.return_value
            cursor.close.side_effect = RuntimeError("secret")
            try:
                with pytest.raises(ExecutionError, match="close Trino query"):
                    relation.query(SqlQuery("SELECT test"))
                mock_connection.query_error = ValueError("secret")
                with pytest.raises(SqlQueryError, match="represented exactly"):
                    relation.query(SqlQuery("SELECT test"))
            finally:
                cursor.close.side_effect = None

    @pytest.mark.parametrize(
        ("name", "kind", "error_type"),
        [
            ("TABLE_NOT_FOUND", "USER_ERROR", ErrorType.NOT_FOUND),
            ("SCHEMA_NOT_FOUND", "USER_ERROR", ErrorType.NOT_FOUND),
            ("CATALOG_NOT_FOUND", "USER_ERROR", ErrorType.NOT_FOUND),
            ("PERMISSION_DENIED", "USER_ERROR", ErrorType.PERMISSION_DENIED),
            ("EXCEEDED_TIME_LIMIT", "INSUFFICIENT_RESOURCES", ErrorType.TIMED_OUT),
            (
                "EXCEEDED_LOCAL_MEMORY_LIMIT",
                "INSUFFICIENT_RESOURCES",
                ErrorType.LIMIT_EXCEEDED,
            ),
            (
                "CLUSTER_OUT_OF_MEMORY",
                "INSUFFICIENT_RESOURCES",
                ErrorType.LIMIT_EXCEEDED,
            ),
            ("NOT_SUPPORTED", "INTERNAL_ERROR", ErrorType.NOT_SUPPORTED),
            ("NO_NODES_AVAILABLE", "INTERNAL_ERROR", ErrorType.UNAVAILABLE),
            ("SERVER_STARTING_UP", "INTERNAL_ERROR", ErrorType.UNAVAILABLE),
            ("SERVER_SHUTTING_DOWN", "INTERNAL_ERROR", ErrorType.UNAVAILABLE),
            ("ICEBERG_FILESYSTEM_ERROR", "EXTERNAL", None),
        ],
    )
    def test_a_failed_query_is_typed_by_its_error_name(
        self, mock_connection: Any, name: str, kind: str, error_type: Any
    ) -> None:
        error_class = TrinoUserError if kind == "USER_ERROR" else TrinoQueryError
        failure = error_class(
            {"errorName": name, "errorType": kind, "message": "secret"},
            query_id="20261029_0002",
        )
        with (
            _source(mock_connection)
            .table("x", catalog="c", schema="s")
            .open_sql() as relation
        ):
            mock_connection.query_error = failure
            with pytest.raises(ExecutionError) as excinfo:
                relation.query(SqlQuery("SELECT test"))

        error = excinfo.value
        assert not isinstance(error, SqlQueryError)
        assert str(error) == f"Trino reported {name}"
        assert (error.error_type, error.engine_code, error.details) == (
            error_type,
            name,
            {"query_id": "20261029_0002"},
        )

    @pytest.mark.parametrize(
        ("name", "error_type"),
        [
            ("DIVISION_BY_ZERO", None),
            ("NOT_SUPPORTED", ErrorType.NOT_SUPPORTED),
            ("COLUMN_NOT_FOUND", ErrorType.NOT_FOUND),
        ],
    )
    def test_a_rejected_expression_is_typed_by_its_name_for_the_checks_error(
        self, mock_connection: Any, name: str, error_type: ErrorType | None
    ) -> None:
        with (
            _source(mock_connection)
            .table("x", catalog="c", schema="s")
            .open_sql() as relation
        ):
            mock_connection.query_error = TrinoUserError(
                {"errorName": name, "message": "secret"},
                query_id="20261029_0003",
            )
            with pytest.raises(SqlQueryError) as excinfo:
                relation.query(SqlQuery("SELECT test"))

        # Worded and typed as Trino's run errors are; it fails only its checks.
        error = excinfo.value
        assert str(error) == f"Trino reported {name}"
        assert (error.error_type, error.engine_code, error.details) == (
            error_type,
            name,
            {"query_id": "20261029_0003"},
        )

    @pytest.mark.parametrize(
        ("failure", "helps"),
        [
            (
                HttpError("error 401: b'Access Denied: Invalid credentials'"),
                "Check the user and the password that the connect function passes.",
            ),
            (
                TrinoConnectionError(
                    "failed to execute: (Caused by SSLError(SSLCertVerificationError("
                    "1, '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed')))"
                ),
                "Check the server's certificate and the host name you connect "
                "to, or pass the authority that signed it with verify=.",
            ),
        ],
        ids=["401", "certificate"],
    )
    def test_a_refused_connection_says_what_to_check(
        self, mock_connection: Any, failure: Exception, helps: str
    ) -> None:
        with (
            _source(mock_connection)
            .table("x", catalog="c", schema="s")
            .open_sql() as relation
        ):
            mock_connection.query_error = failure
            with pytest.raises(ExecutionError) as excinfo:
                relation.query(SqlQuery("SELECT test"))

        assert excinfo.value.helps == helps

    @pytest.mark.parametrize(
        ("failure", "message", "error_type"),
        [
            (
                TrinoConnectionError("secret host"),
                "Trino could not be reached (TrinoConnectionError)",
                ErrorType.UNAVAILABLE,
            ),
            (
                Http503Error("secret"),
                "Trino could not be reached (Http503Error)",
                ErrorType.UNAVAILABLE,
            ),
            (
                Http504Error("secret"),
                "Trino did not answer in time (Http504Error)",
                ErrorType.TIMED_OUT,
            ),
            (
                TrinoAuthError("secret"),
                "Trino refused the login (TrinoAuthError)",
                ErrorType.PERMISSION_DENIED,
            ),
            # As the driver raises it for a wrong password.
            (
                HttpError("error 401: b'Access Denied: Invalid credentials'"),
                "Trino refused the login (HttpError)",
                ErrorType.PERMISSION_DENIED,
            ),
            # As the driver raises it for a certificate it does not trust.
            (
                TrinoConnectionError(
                    "failed to execute: HTTPSConnectionPool(host='secret', "
                    "port=8443): Max retries exceeded with url: /v1/statement "
                    "(Caused by SSLError(SSLCertVerificationError(1, '[SSL: "
                    "CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
                    "unable to get local issuer certificate (_ssl.c:1010)')))"
                ),
                "Trino presented a certificate that is not trusted "
                "(TrinoConnectionError)",
                ErrorType.PERMISSION_DENIED,
            ),
            (
                HttpError("error 500: b'secret'"),
                "Trino failed (HttpError)",
                None,
            ),
        ],
        ids=["connection", "503", "504", "auth", "401", "certificate", "500"],
    )
    def test_a_failure_without_a_name_is_typed_by_its_class(
        self, mock_connection: Any, failure: Exception, message: str, error_type: Any
    ) -> None:
        with (
            _source(mock_connection)
            .table("x", catalog="c", schema="s")
            .open_sql() as relation
        ):
            mock_connection.query_error = failure
            with pytest.raises(ExecutionError) as excinfo:
                relation.query(SqlQuery("SELECT test"))

        assert str(excinfo.value) == message
        assert (excinfo.value.error_type, excinfo.value.engine_code) == (
            error_type,
            None,
        )
