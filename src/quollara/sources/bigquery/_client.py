"""Google client boundary for native reads, query jobs and evidence transfer."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from typing import Any, cast

import pyarrow as pa

from quollara.core import engine_jobs
from quollara.core.errors import (
    DatasetNotFoundError,
    Detail,
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
)
from quollara.core.result import (
    Consistency,
    FingerprintCovers,
    FingerprintKind,
    SourceInfo,
    SourceKind,
)
from quollara.core.sql import (
    SqlInvalidValues,
    SqlParameter,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    SqlWhere,
)
from quollara.sources._engine import UNMAPPED, Meaning, engine_error
from quollara.sources.bigquery._schema import declared_schema
from quollara.sources.bigquery._source import BigQueryTable


def _quote(name: str) -> str:
    return "`" + name.replace("\\", "\\\\").replace("`", "\\`") + "`"


def _parameter(parameter: SqlParameter) -> Any:
    from google.cloud import bigquery

    dtype = parameter.type
    if pa.types.is_boolean(dtype):
        kind = "BOOL"
    elif pa.types.is_integer(dtype):
        kind = "INT64"
    elif pa.types.is_floating(dtype):
        kind = "FLOAT64"
    elif pa.types.is_decimal(dtype):
        kind = "BIGNUMERIC"
    elif pa.types.is_date(dtype):
        kind = "DATE"
    elif pa.types.is_timestamp(dtype):
        kind = "TIMESTAMP" if dtype.tz is not None else "DATETIME"
    elif pa.types.is_time(dtype):
        kind = "TIME"
    else:
        kind = "STRING"
    value = parameter.value
    if kind == "DATETIME" and isinstance(value, datetime):
        # The client library writes the year with strftime, which gives
        # year 1 as "1", and BigQuery refuses it; ISO text keeps four digits.
        value = value.isoformat(timespec="microseconds")
    return bigquery.ScalarQueryParameter(parameter.name, kind, cast(Any, value))


# What BigQuery's error reasons mean, as its troubleshooting page documents
# them. The client reports a reason it does not know, such as
# bytesBilledLimitExceeded, as HTTP 500, so the reason decides, never the
# status.
_REASONS = {
    "notFound": Meaning(ErrorType.NOT_FOUND),
    "accessDenied": Meaning(ErrorType.PERMISSION_DENIED),
    "billingNotEnabled": Meaning(
        ErrorType.PERMISSION_DENIED,
        helps="Enable billing for the project that runs the queries.",
    ),
    "bytesBilledLimitExceeded": Meaning(
        ErrorType.LIMIT_EXCEEDED,
        "refused the query: it would bill more than maximum_bytes_billed allows",
        "Raise maximum_bytes_billed, or check fewer rows with where=.",
    ),
    "quotaExceeded": Meaning(ErrorType.LIMIT_EXCEEDED),
    "rateLimitExceeded": Meaning(
        ErrorType.LIMIT_EXCEEDED, helps="Wait a moment, and run again."
    ),
    "resourcesExceeded": Meaning(ErrorType.LIMIT_EXCEEDED),
    "responseTooLarge": Meaning(ErrorType.LIMIT_EXCEEDED),
    "billingTierLimitExceeded": Meaning(ErrorType.LIMIT_EXCEEDED),
    "timeout": Meaning(ErrorType.TIMED_OUT),
    "backendError": Meaning(ErrorType.UNAVAILABLE),
    "internalError": Meaning(ErrorType.UNAVAILABLE),
    "jobBackendError": Meaning(ErrorType.UNAVAILABLE),
    "jobInternalError": Meaning(ErrorType.UNAVAILABLE),
    "tableUnavailable": Meaning(ErrorType.UNAVAILABLE),
    "notImplemented": Meaning(ErrorType.NOT_SUPPORTED),
}

_NO_CREDENTIALS = Meaning(
    ErrorType.PERMISSION_DENIED,
    "found no usable credentials",
    "Sign in with gcloud auth application-default login, or give the source a client.",
)
# Credentials found, as Application Default Credentials or a client's, that
# Google refused or could not renew, such as an expired token.
_REFUSED_CREDENTIALS = Meaning(
    ErrorType.PERMISSION_DENIED,
    "refused the credentials",
    "Sign in again with gcloud auth application-default login, or check the "
    "credentials of the client you give the source.",
)


def _failure(
    exc: BaseException,
    error: type[QuollaraError] = ExecutionError,
    job: Any = None,
    cap: int | None = None,
) -> QuollaraError:
    """Says what went wrong in BigQuery, by its reason; never its message."""
    import requests
    from google.api_core.exceptions import (
        BadGateway,
        DeadlineExceeded,
        GatewayTimeout,
        ServiceUnavailable,
    )
    from google.auth.exceptions import DefaultCredentialsError, RefreshError

    reason = _reason(exc)
    details = _details(job)
    if reason is not None:
        meaning = _REASONS.get(reason, UNMAPPED)
        if reason == "bytesBilledLimitExceeded" and cap is not None:
            details["maximum_bytes_billed"] = cap
    elif isinstance(exc, DefaultCredentialsError):
        meaning = _NO_CREDENTIALS
    elif isinstance(exc, RefreshError):
        meaning = _REFUSED_CREDENTIALS
    # Without a reason, only statuses that BigQuery gives one meaning decide;
    # it answers 403 for a quota as well as for a denied permission.
    elif isinstance(exc, BadGateway | ServiceUnavailable):
        meaning = Meaning(ErrorType.UNAVAILABLE)
    elif isinstance(exc, GatewayTimeout | DeadlineExceeded):
        meaning = Meaning(ErrorType.TIMED_OUT)
    elif isinstance(exc, requests.Timeout | TimeoutError):
        meaning = Meaning(ErrorType.TIMED_OUT, "did not answer in time")
    elif isinstance(exc, requests.ConnectionError):
        meaning = Meaning(ErrorType.UNAVAILABLE, "could not be reached")
    else:
        meaning = UNMAPPED
    return engine_error("BigQuery", reason, meaning, exc, error=error, details=details)


def _reason(exc: BaseException) -> str | None:
    """The first reason a Google API error gives, such as ``"notFound"``."""
    from google.api_core.exceptions import GoogleAPICallError

    if not isinstance(exc, GoogleAPICallError):
        return None
    for error in exc.errors:
        if isinstance(error, dict) and error.get("reason"):
            return str(error["reason"])
    return None


def _details(job: Any) -> dict[str, Detail]:
    # A job's ID and location find it in the console and in INFORMATION_SCHEMA.
    return {} if job is None else {"job_id": job.job_id, "location": job.location}


def _needs_partition_filter(table: Any) -> SourceError:
    """The error for a table that BigQuery reads only through a partition filter."""
    partitioning = table.time_partitioning or table.range_partitioning
    column = getattr(partitioning, "field", None)
    if column is None:
        # Ingestion-time partitions are told by a pseudo-column, which a
        # suite cannot name.
        return SourceError(
            "the table requires a filter on its ingestion-time partitions",
            error_type=ErrorType.NOT_SUPPORTED,
        )
    return SourceError(
        f"the table requires a filter on its partitioning column {column!r}",
        error_type=ErrorType.INVALID_DEFINITION,
        helps=f"Give the suite a where= that selects partitions by {column}.",
    )


class _Relation:
    """The native table as of one server timestamp, through time travel."""

    def __init__(
        self,
        dataset: BigQueryTable,
        client: Any,
        schema: pa.Schema,
        location: str | None,
    ) -> None:
        self.dataset = dataset
        self.client = client
        self.schema = schema
        self.location = location
        self.source = SqlQuery(_quote(dataset.table_id))
        self.order = tuple(dataset.order_by)
        self.snapshot = SourceInfo(
            name=f"bigquery://{dataset.table_id}", taken_at=datetime.now(UTC)
        )
        # BigQuery holds every value as its column's type.
        self.invalid_values: dict[str, SqlInvalidValues] = {}
        self.active = True

    def _job(self, query: SqlQuery) -> Any:
        from google.api_core.exceptions import BadRequest, GoogleAPICallError
        from google.cloud import bigquery

        if not self.active:
            raise ExecutionError("BigQuery read has been released")
        source = self.dataset.source
        labels = {"application": "quollara"}
        if (run_id := engine_jobs.run_id()) is not None:
            # Finds a run's jobs, their cost and plans, in INFORMATION_SCHEMA.
            labels["quollara_run_id"] = run_id
        config = bigquery.QueryJobConfig(
            maximum_bytes_billed=source.maximum_bytes_billed,
            job_timeout_ms=max(1, int(source.timeout * 1000)),
            use_query_cache=False,
            use_legacy_sql=False,
            dry_run=False,
            destination=None,
            write_disposition=None,
            create_disposition=None,
            connection_properties=[],
            labels=labels,
            query_parameters=[_parameter(p) for p in query.parameters],
        )
        job = None
        try:
            job = self.client.query(
                query.text,
                job_config=config,
                location=self.location,
                project=source.project,
                timeout=source.timeout,
                job_retry=None,
            )
            engine_jobs.sent(job.job_id)
            return job.result(timeout=source.timeout, job_retry=None)
        except BadRequest as exc:
            # Rejected: the shared execution tries fewer checks per query.
            raise _failure(exc, SqlQueryError, job=job) from exc
        except (GoogleAPICallError, TimeoutError) as exc:
            if job is not None:
                with suppress(GoogleAPICallError, TimeoutError):
                    job.cancel(timeout=source.timeout)
            raise _failure(exc, job=job, cap=source.maximum_bytes_billed) from exc

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        return [dict(row.items()) for row in self._job(query)]

    def fetch(self, query: SqlQuery) -> pa.Table:
        result = self._job(query)
        return cast(
            pa.Table,
            result.to_arrow(
                create_bqstorage_client=False, timeout=self.dataset.source.timeout
            ),
        )

    def close(self) -> None:
        # A read at a point in time holds nothing on the server.
        self.active = False


@contextmanager
def open_table(
    dataset: BigQueryTable, where: SqlWhere | None = None
) -> Iterator[SqlRelation]:
    """Acquires native data and its declared schema as one verified read.

    Args:
        dataset: Fully qualified table and client access settings.
        where: Makes the condition that selects the rows to read, or None.

    Yields:
        The table as of one server timestamp, read in place by every query:
        only the rows the condition selects, if there is one.

    Raises:
        SourceError: If acquisition fails, source metadata changes, the
            object is not a native table, or the condition cannot be made.
    """
    try:
        from google.cloud import bigquery
    except ImportError as exc:
        raise SourceError(f"the BigQuery client failed to load: {exc}") from exc
    source = dataset.source
    client = source.client
    owned = client is None
    relation = None
    try:
        if owned:
            client = bigquery.Client(project=source.project, location=source.location)
        try:
            before = client.get_table(dataset.table_id, timeout=source.timeout)
        except Exception as exc:
            # No such project, dataset or table: the table is not there.
            if _reason(exc) == "notFound":
                raise _failure(exc, DatasetNotFoundError) from exc
            raise
        if (
            before.table_type != "TABLE"
            or before.external_data_configuration is not None
        ):
            raise SourceError(
                "BigQuery source accepts native tables only",
                error_type=ErrorType.NOT_SUPPORTED,
            )
        schema = declared_schema([field.to_api_repr() for field in before.schema])
        unknown = set(dataset.order_by) - set(schema.names)
        if unknown:
            raise SourceError(
                f"order_by columns not found: {sorted(unknown)}",
                error_type=ErrorType.NOT_FOUND,
            )
        if where is None and before.require_partition_filter:
            # BigQuery would refuse every query; say why before any is billed.
            raise _needs_partition_filter(before)
        condition = None if where is None else where(schema)
        relation = _Relation(
            dataset, client, schema, source.location or before.location
        )
        # The server's clock, not this machine's, decides what the read sees.
        read_at = relation.query(SqlQuery("SELECT CURRENT_TIMESTAMP() AS read_at"))[0][
            "read_at"
        ]
        read = f"{_quote(dataset.table_id)} FOR SYSTEM_TIME AS OF @read_at"
        parameters: tuple[SqlParameter, ...] = (
            SqlParameter("read_at", read_at, pa.timestamp("us", tz="UTC")),
        )
        if condition is not None:
            # Every query reads through this subquery, so BigQuery prunes
            # the partitions the condition rules out.
            read = f"(SELECT * FROM {read} WHERE {condition.text})"
            parameters += condition.parameters
        relation.source = SqlQuery(read, parameters)
        after = client.get_table(dataset.table_id, timeout=source.timeout)
        if before.etag != after.etag:
            raise SourceError(
                "BigQuery table changed while acquiring its declared schema",
                error_type=ErrorType.UNAVAILABLE,
            )
        relation.snapshot = SourceInfo(
            name=f"bigquery://{dataset.table_id}",
            kind=SourceKind.TABLE,
            taken_at=datetime.now(UTC),
            data_as_of=read_at,
            modified_at=before.modified,
            fingerprint_kind=FingerprintKind.ETAG if before.etag is not None else None,
            fingerprint=before.etag,
            fingerprint_covers=(
                FingerprintCovers.TABLE_METADATA if before.etag is not None else None
            ),
            consistency=Consistency.TIME_TRAVEL,
            details={
                "location": relation.location or "inferred",
                "ordering": ", ".join(dataset.order_by) or "run-local arbitrary order",
            },
        )
    except Exception as exc:
        if owned and client is not None:
            client.close()
        if isinstance(exc, SourceError):
            raise
        if isinstance(exc, QuollaraError):
            # A read raises SourceError; the chain keeps what the error says.
            raise SourceError(str(exc)) from exc
        raise _failure(exc, SourceError) from exc
    try:
        yield relation
    finally:
        relation.close()
        if owned:
            client.close()
