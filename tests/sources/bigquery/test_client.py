from datetime import UTC, date, datetime, time
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock, create_autospec

import pyarrow as pa
import pytest
import requests
from google.api_core.exceptions import (
    BadRequest,
    Forbidden,
    GatewayTimeout,
    InternalServerError,
    NotFound,
    ServiceUnavailable,
)
from google.auth.exceptions import DefaultCredentialsError, RefreshError
from google.cloud import bigquery

from quollara.core import engine_jobs
from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    SourceError,
    details_of,
    error_type_of,
)
from quollara.core.result import (
    Consistency,
    EngineJob,
    FingerprintCovers,
    FingerprintKind,
    SourceKind,
    Step,
)
from quollara.core.sql import SqlParameter, SqlQuery, SqlQueryError
from quollara.sources.bigquery import BigQuery
from quollara.sources.bigquery._client import _parameter


@pytest.fixture
def mock_client() -> Any:
    client = create_autospec(bigquery.Client, instance=True)
    table = bigquery.Table(
        "project.dataset.table",
        schema=[bigquery.SchemaField("amount", "NUMERIC", precision=10, scale=2)],
    )
    table._properties.update(
        {"type": "TABLE", "etag": "stable", "lastModifiedTime": "1760000000000"}
    )
    client.get_table.return_value = table
    job = create_autospec(bigquery.QueryJob, instance=True)
    job.job_id, job.location = "job-1", "US"
    job.session_info = SimpleNamespace(session_id="session")
    job.result.return_value = [
        bigquery.Row((datetime(2026, 1, 1, tzinfo=UTC),), {"read_at": 0})
    ]
    client.query.return_value = job
    return client


class TestOpenTable:
    def test_declared_types_and_provenance_survive_acquisition(
        self, mock_client: Any
    ) -> None:
        source = BigQuery(
            client=mock_client, location="US", maximum_bytes_billed=1024, timeout=7
        )
        with source.table("project.dataset.table").open_sql() as relation:
            assert relation.schema.field("amount").type == pa.decimal128(10, 2)
            assert relation.snapshot.name == "bigquery://project.dataset.table"
            snapshot = relation.snapshot
            assert snapshot.kind is SourceKind.TABLE
            assert snapshot.data_as_of == datetime(2026, 1, 1, tzinfo=UTC)
            assert snapshot.fingerprint_kind is FingerprintKind.ETAG
            assert snapshot.fingerprint == "stable"
            assert snapshot.fingerprint_covers is FingerprintCovers.TABLE_METADATA
            assert snapshot.consistency is Consistency.TIME_TRAVEL
            assert snapshot.engine_version is None
            assert snapshot.details == {
                "location": "US",
                "ordering": "run-local arbitrary order",
            }
            assert relation.source.text == (
                "`project.dataset.table` FOR SYSTEM_TIME AS OF @read_at"
            )
            assert [(p.name, p.value) for p in relation.source.parameters] == [
                ("read_at", datetime(2026, 1, 1, tzinfo=UTC))
            ]
            # Acquisition asks the server's time; it copies nothing.
            assert mock_client.query.call_count == 1
            config = mock_client.query.call_args_list[0].kwargs["job_config"]
            assert not config.create_session
            assert config.maximum_bytes_billed == 1024
            assert int(config.job_timeout_ms) == 7000
            assert config.to_api_repr()["query"]["destinationTable"] is None
            assert config.use_legacy_sql is False
            assert config.dry_run is False
        mock_client.close.assert_not_called()
        assert mock_client.query.call_count == 1
        with pytest.raises(ExecutionError, match="released"):
            relation.query(SqlQuery("SELECT 1"))

    def test_an_unavailable_etag_leaves_all_fingerprint_fields_unknown(
        self, mock_client: Any
    ) -> None:
        mock_client.get_table.return_value._properties.pop("etag")
        with (
            BigQuery(client=mock_client)
            .table("project.dataset.table")
            .open_sql() as relation
        ):
            snapshot = relation.snapshot
            assert snapshot.fingerprint_kind is None
            assert snapshot.fingerprint is None
            assert snapshot.fingerprint_covers is None
            assert snapshot.consistency is Consistency.TIME_TRAVEL

    def test_metadata_changes_abort_instead_of_guessing_types(
        self, mock_client: Any
    ) -> None:
        before = mock_client.get_table.return_value
        after = bigquery.Table.from_api_repr(
            {**before.to_api_repr(), "etag": "changed"}
        )
        mock_client.get_table.side_effect = [before, after]
        with (
            pytest.raises(SourceError, match="changed while acquiring"),
            BigQuery(client=mock_client).table("project.dataset.table").open_sql(),
        ):
            pytest.fail("must not acquire an inconsistent read")

    def test_views_are_refused(self, mock_client: Any) -> None:
        mock_client.get_table.return_value._properties["type"] = "VIEW"
        with (
            pytest.raises(SourceError, match="native tables only"),
            BigQuery(client=mock_client).table("project.dataset.table").open_sql(),
        ):
            pytest.fail("views have no native-table guarantee")
        mock_client.query.assert_not_called()

    def test_missing_order_columns_are_refused_before_jobs(
        self, mock_client: Any
    ) -> None:
        with (
            pytest.raises(SourceError, match="order_by columns"),
            BigQuery(client=mock_client)
            .table("project.dataset.table", order_by=["missing"])
            .open_sql(),
        ):
            pytest.fail("ordering must reference a declared column")
        mock_client.query.assert_not_called()

    def test_owned_clients_are_closed(
        self, mock_client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "google.cloud.bigquery.Client", lambda **kwargs: mock_client
        )
        with BigQuery(project="project").table("project.dataset.table").open_sql():
            pass
        mock_client.close.assert_called_once()

    def test_failed_acquisition_closes_owned_clients(
        self, mock_client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_client.get_table.side_effect = cast(Any, Forbidden)(
            "Access Denied: Table project:dataset.table",
            errors=[{"reason": "accessDenied"}],
        )
        monkeypatch.setattr(
            "google.cloud.bigquery.Client", lambda **kwargs: mock_client
        )
        with (
            pytest.raises(SourceError) as excinfo,
            BigQuery(project="project").table("project.dataset.table").open_sql(),
        ):
            pytest.fail("permission failure must be a source error")
        mock_client.close.assert_called_once()
        error = excinfo.value
        assert str(error) == "BigQuery reported accessDenied"
        assert (error.error_type, error.engine_code) == (
            ErrorType.PERMISSION_DENIED,
            "accessDenied",
        )

    @pytest.mark.parametrize(
        ("failure", "message", "error_type"),
        [
            (
                cast(Any, NotFound)(
                    "Not found: Table project:dataset.table",
                    errors=[{"reason": "notFound"}],
                ),
                "BigQuery reported notFound",
                ErrorType.NOT_FOUND,
            ),
            (
                requests.ConnectionError("bigquery.googleapis.com unreachable"),
                "BigQuery could not be reached (ConnectionError)",
                ErrorType.UNAVAILABLE,
            ),
            (
                requests.ReadTimeout("read timed out"),
                "BigQuery did not answer in time (ReadTimeout)",
                ErrorType.TIMED_OUT,
            ),
            (
                cast(Any, Forbidden)("rate limited, without a reason"),
                "BigQuery failed (Forbidden)",
                None,
            ),
        ],
        ids=["not-found", "unreachable", "timeout", "no-reason"],
    )
    def test_a_failed_lookup_is_typed_without_googles_text(
        self, mock_client: Any, failure: Exception, message: str, error_type: Any
    ) -> None:
        mock_client.get_table.side_effect = failure
        with (
            pytest.raises(SourceError) as excinfo,
            BigQuery(client=mock_client).table("project.dataset.table").open_sql(),
        ):
            pytest.fail("a failed lookup must not open the read")
        assert str(excinfo.value) == message
        assert excinfo.value.error_type == error_type
        # Only a table that is not there is told apart, for a delivery.
        assert isinstance(excinfo.value, DatasetNotFoundError) is (
            error_type is ErrorType.NOT_FOUND
        )

    @pytest.mark.parametrize(
        ("partitioning", "message", "error_type"),
        [
            (
                {"timePartitioning": {"type": "DAY", "field": "day"}},
                "the table requires a filter on its partitioning column 'day'",
                ErrorType.INVALID_DEFINITION,
            ),
            (
                {"timePartitioning": {"type": "DAY"}},
                "the table requires a filter on its ingestion-time partitions",
                ErrorType.NOT_SUPPORTED,
            ),
        ],
        ids=["column", "ingestion-time"],
    )
    def test_a_table_that_requires_a_partition_filter_needs_a_where(
        self,
        mock_client: Any,
        partitioning: dict[str, Any],
        message: str,
        error_type: Any,
    ) -> None:
        mock_client.get_table.return_value._properties.update(
            {"requirePartitionFilter": True, **partitioning}
        )
        table = BigQuery(client=mock_client).table("project.dataset.table")
        with pytest.raises(SourceError) as excinfo, table.open_sql():
            pytest.fail("BigQuery would refuse every query of the run")

        assert str(excinfo.value) == message
        assert excinfo.value.error_type == error_type
        mock_client.query.assert_not_called()
        with table.open_sql(lambda schema: SqlQuery("TRUE")):
            pass

    def test_a_query_that_fails_while_reading_fails_the_read(
        self, mock_client: Any
    ) -> None:
        mock_client.query.return_value.result.side_effect = cast(
            Any, ServiceUnavailable
        )("offline")
        table = BigQuery(client=mock_client).table("project.dataset.table")
        with pytest.raises(SourceError) as excinfo, table.open_sql():
            pytest.fail("a read whose time query failed must not open")

        error = excinfo.value
        assert str(error) == "BigQuery failed (ServiceUnavailable)"
        assert (error_type_of(error), details_of(error)) == (
            ErrorType.UNAVAILABLE,
            {"job_id": "job-1", "location": "US"},
        )

    def test_missing_credentials_say_how_to_sign_in(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def no_credentials(**kwargs: Any) -> Any:
            raise cast(Any, DefaultCredentialsError)(
                "File /secret/key.json was not found."
            )

        monkeypatch.setattr("google.cloud.bigquery.Client", no_credentials)
        with (
            pytest.raises(SourceError) as excinfo,
            BigQuery(project="project").table("project.dataset.table").open_sql(),
        ):
            pytest.fail("a read without credentials must not open")
        error = excinfo.value
        assert str(error) == (
            "BigQuery found no usable credentials (DefaultCredentialsError)"
        )
        assert (error.error_type, error.helps) == (
            ErrorType.PERMISSION_DENIED,
            "Sign in with gcloud auth application-default login, or give the "
            "source a client.",
        )

    def test_refused_credentials_say_what_to_check(self) -> None:
        # As a client gives it for a token Google does not accept.
        client = Mock()
        client.get_table.side_effect = cast(Any, RefreshError)(
            "('invalid_grant: secret', {'error': 'invalid_grant'})"
        )
        with (
            pytest.raises(SourceError) as excinfo,
            BigQuery(client=client).table("project.dataset.table").open_sql(),
        ):
            pytest.fail("a read with refused credentials must not open")
        error = excinfo.value
        assert str(error) == "BigQuery refused the credentials (RefreshError)"
        assert (error.error_type, error.helps) == (
            ErrorType.PERMISSION_DENIED,
            "Sign in again with gcloud auth application-default login, or check "
            "the credentials of the client you give the source.",
        )

    def test_a_condition_selects_the_rows_every_query_reads(
        self, mock_client: Any
    ) -> None:
        schemas: list[pa.Schema] = []
        above = SqlParameter("w0", Decimal("1.50"), pa.decimal128(3, 2))

        def where(schema: pa.Schema) -> SqlQuery:
            schemas.append(schema)
            return SqlQuery("`amount` > @w0", (above,))

        table = BigQuery(client=mock_client).table("project.dataset.table")
        with table.open_sql(where) as relation:
            assert relation.source.text == (
                "(SELECT * FROM `project.dataset.table` FOR SYSTEM_TIME AS OF "
                "@read_at WHERE `amount` > @w0)"
            )
            assert [p.name for p in relation.source.parameters] == ["read_at", "w0"]
            assert relation.source.parameters[1] == above
        assert schemas == [pa.schema([("amount", pa.decimal128(10, 2))])]

    def test_a_condition_that_cannot_be_made_keeps_its_message(
        self, mock_client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "google.cloud.bigquery.Client", lambda **kwargs: mock_client
        )
        message = "where=: column 'day' not found"

        def where(schema: pa.Schema) -> SqlQuery:
            raise SourceError(message)

        table = BigQuery(project="project").table("project.dataset.table")
        with pytest.raises(SourceError) as excinfo, table.open_sql(where):
            pytest.fail("a read without its condition must not open")

        assert str(excinfo.value) == message
        mock_client.query.assert_not_called()
        mock_client.close.assert_called_once()


class TestRelation:
    def test_every_job_is_the_runs_work_and_carries_the_runs_id(
        self, mock_client: Any
    ) -> None:
        compute = create_autospec(bigquery.QueryJob, instance=True)
        compute.job_id, compute.location = "job-2", "US"
        compute.result.return_value = []
        read_at = mock_client.query.return_value
        mock_client.query.side_effect = [read_at, compute]
        table = BigQuery(client=mock_client).table("project.dataset.table")

        with engine_jobs.recording("6f0d3c2e-run") as log, table.open_sql() as relation:
            log.step = Step.COMPUTE
            relation.query(SqlQuery("SELECT 1"))

        assert log.jobs == (
            EngineJob(Step.READ, "job-1"),
            EngineJob(Step.COMPUTE, "job-2"),
        )
        for call in mock_client.query.call_args_list:
            assert call.kwargs["job_config"].labels == {
                "application": "quollara",
                "quollara_run_id": "6f0d3c2e-run",
            }

    def test_outside_a_run_jobs_carry_only_the_application(
        self, mock_client: Any
    ) -> None:
        with BigQuery(client=mock_client).table("project.dataset.table").open_sql():
            pass

        config = mock_client.query.call_args.kwargs["job_config"]
        assert config.labels == {"application": "quollara"}

    def test_a_job_that_fails_is_the_runs_work_too(self, mock_client: Any) -> None:
        table = BigQuery(client=mock_client).table("project.dataset.table")
        with engine_jobs.recording("run-1") as log, table.open_sql() as relation:
            mock_client.query.return_value.result.side_effect = [
                cast(Any, InternalServerError)(
                    "failed", errors=[{"reason": "resourcesExceeded"}]
                )
            ]
            with pytest.raises(ExecutionError):
                relation.query(SqlQuery("SELECT 1"))

        assert [job.job_id for job in log.jobs] == ["job-1", "job-1"]

    def test_a_job_bigquery_never_created_has_no_id(self, mock_client: Any) -> None:
        table = BigQuery(client=mock_client).table("project.dataset.table")
        with engine_jobs.recording("run-1") as log, table.open_sql() as relation:
            mock_client.query.side_effect = cast(Any, ServiceUnavailable)("offline")
            with pytest.raises(ExecutionError):
                relation.query(SqlQuery("SELECT 1"))

        assert [job.job_id for job in log.jobs] == ["job-1"]

    def test_rejected_queries_do_not_release_the_read(self, mock_client: Any) -> None:
        with (
            BigQuery(client=mock_client)
            .table("project.dataset.table")
            .open_sql() as relation
        ):
            mock_client.query.side_effect = [
                cast(Any, BadRequest)(
                    "Bad int64 value: abc", errors=[{"reason": "invalidQuery"}]
                ),
                mock_client.query.return_value,
            ]
            with pytest.raises(SqlQueryError) as excinfo:
                relation.query(SqlQuery("SELECT broken"))
            assert relation.query(SqlQuery("SELECT good"))[0]["read_at"].year == 2026
            mock_client.query.side_effect = None
        # BigQuery's text can quote values; the run logs it.
        assert str(excinfo.value) == "BigQuery reported invalidQuery"
        assert excinfo.value.engine_code == "invalidQuery"

    @pytest.mark.parametrize(
        ("failure", "message", "error_type"),
        [
            (
                cast(Any, ServiceUnavailable)("offline"),
                "BigQuery failed (ServiceUnavailable)",
                ErrorType.UNAVAILABLE,
            ),
            (
                cast(Any, GatewayTimeout)("late"),
                "BigQuery failed (GatewayTimeout)",
                ErrorType.TIMED_OUT,
            ),
            (
                TimeoutError("late"),
                "BigQuery did not answer in time (TimeoutError)",
                ErrorType.TIMED_OUT,
            ),
        ],
        ids=["unavailable", "gateway-timeout", "client-timeout"],
    )
    def test_job_failures_are_execution_errors(
        self, mock_client: Any, failure: Exception, message: str, error_type: Any
    ) -> None:
        with (
            BigQuery(client=mock_client)
            .table("project.dataset.table")
            .open_sql() as relation
        ):
            mock_client.query.return_value.result.side_effect = [failure, []]
            with pytest.raises(ExecutionError) as excinfo:
                relation.query(SqlQuery("SELECT 1"))
            mock_client.query.return_value.cancel.assert_called_once()
        assert str(excinfo.value) == message
        assert excinfo.value.error_type == error_type
        assert excinfo.value.details == {"job_id": "job-1", "location": "US"}

    @pytest.mark.parametrize(
        ("reason", "error_type"),
        [
            ("notFound", ErrorType.NOT_FOUND),
            ("accessDenied", ErrorType.PERMISSION_DENIED),
            ("billingNotEnabled", ErrorType.PERMISSION_DENIED),
            ("quotaExceeded", ErrorType.LIMIT_EXCEEDED),
            ("rateLimitExceeded", ErrorType.LIMIT_EXCEEDED),
            ("resourcesExceeded", ErrorType.LIMIT_EXCEEDED),
            ("responseTooLarge", ErrorType.LIMIT_EXCEEDED),
            ("billingTierLimitExceeded", ErrorType.LIMIT_EXCEEDED),
            ("timeout", ErrorType.TIMED_OUT),
            ("backendError", ErrorType.UNAVAILABLE),
            ("internalError", ErrorType.UNAVAILABLE),
            ("jobBackendError", ErrorType.UNAVAILABLE),
            ("jobInternalError", ErrorType.UNAVAILABLE),
            ("tableUnavailable", ErrorType.UNAVAILABLE),
            ("notImplemented", ErrorType.NOT_SUPPORTED),
            ("stopped", None),
        ],
    )
    def test_a_failed_job_is_typed_by_its_reason_not_its_status(
        self, mock_client: Any, reason: str, error_type: Any
    ) -> None:
        # The client reports a reason it does not know as HTTP 500.
        failure = cast(Any, InternalServerError)(
            "the job failed", errors=[{"reason": reason}]
        )
        with (
            BigQuery(client=mock_client)
            .table("project.dataset.table")
            .open_sql() as relation
        ):
            mock_client.query.return_value.result.side_effect = [failure]
            with pytest.raises(ExecutionError) as excinfo:
                relation.query(SqlQuery("SELECT 1"))
        error = excinfo.value
        assert str(error) == f"BigQuery reported {reason}"
        assert (error.error_type, error.engine_code) == (error_type, reason)

    def test_a_query_over_the_byte_cap_says_to_raise_it(self, mock_client: Any) -> None:
        failure = cast(Any, InternalServerError)(
            "Query exceeded limit for bytes billed: 1048576.",
            errors=[{"reason": "bytesBilledLimitExceeded"}],
        )
        source = BigQuery(client=mock_client, maximum_bytes_billed=1024**2)
        with source.table("project.dataset.table").open_sql() as relation:
            mock_client.query.return_value.result.side_effect = [failure]
            with pytest.raises(ExecutionError) as excinfo:
                relation.query(SqlQuery("SELECT 1"))
        error = excinfo.value
        assert str(error) == (
            "BigQuery refused the query: it would bill more than "
            "maximum_bytes_billed allows (bytesBilledLimitExceeded)"
        )
        assert (error.error_type, error.helps) == (
            ErrorType.LIMIT_EXCEEDED,
            "Raise maximum_bytes_billed, or check fewer rows with where=.",
        )
        assert error.details == {
            "job_id": "job-1",
            "location": "US",
            "maximum_bytes_billed": 1048576,
        }

    def test_fetch_uses_arrow_without_storage_api(self, mock_client: Any) -> None:
        with (
            BigQuery(client=mock_client)
            .table("project.dataset.table")
            .open_sql() as relation
        ):
            mock_rows = Mock()
            expected = pa.table({"amount": [Decimal("1.10")]})
            mock_rows.to_arrow.return_value = expected
            mock_client.query.return_value.result.return_value = mock_rows
            assert relation.fetch(SqlQuery("SELECT amount")) is expected
            mock_rows.to_arrow.assert_called_once_with(
                create_bqstorage_client=False, timeout=60
            )


class TestParameter:
    @pytest.mark.parametrize(
        ("dtype", "value", "kind"),
        [
            (pa.bool_(), True, "BOOL"),
            (pa.int64(), 1, "INT64"),
            (pa.float64(), 1.0, "FLOAT64"),
            (pa.decimal128(10, 2), Decimal("1.10"), "BIGNUMERIC"),
            (pa.date32(), date(2026, 1, 1), "DATE"),
            (pa.timestamp("us"), datetime(2026, 1, 1), "DATETIME"),
            (
                pa.timestamp("us", tz="UTC"),
                datetime(2026, 1, 1, tzinfo=UTC),
                "TIMESTAMP",
            ),
            (pa.time64("us"), time(12), "TIME"),
            (pa.string(), "quoted'\\", "STRING"),
        ],
    )
    def test_transport_keeps_type_and_value(
        self, dtype: pa.DataType, value: Any, kind: str
    ) -> None:
        parameter = _parameter(SqlParameter("p0", value, dtype))
        assert parameter.type_ == kind
        # A DATETIME is sent as ISO text; see the test below.
        sent = value.isoformat(timespec="microseconds") if kind == "DATETIME" else value
        assert parameter.value == sent
        assert "parameterValue" in parameter.to_api_repr()

    @pytest.mark.parametrize(
        "value", [datetime(1, 1, 1), datetime(999, 12, 31, 23, 59, 59, 999999)]
    )
    def test_a_datetime_before_year_1000_keeps_four_year_digits(
        self, value: datetime
    ) -> None:
        sent = _parameter(SqlParameter("p0", value, pa.timestamp("us")))

        assert sent.to_api_repr()["parameterValue"]["value"] == (
            value.isoformat(timespec="microseconds")
        )
        assert sent.to_api_repr()["parameterValue"]["value"].startswith("0")
