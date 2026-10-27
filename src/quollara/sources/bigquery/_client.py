"""Google client boundary for native reads, query jobs and evidence transfer."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from typing import Any, cast

import pyarrow as pa

from quollara.core.errors import ExecutionError, SourceError
from quollara.core.result import SnapshotInfo
from quollara.core.sql import (
    SqlParameter,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    SqlWhere,
)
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
    return bigquery.ScalarQueryParameter(
        parameter.name, kind, cast(Any, parameter.value)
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
        self.snapshot = SnapshotInfo(
            source=f"bigquery://{dataset.table_id}", taken_at=datetime.now(UTC)
        )
        self.active = True

    def _job(self, query: SqlQuery) -> Any:
        from google.api_core.exceptions import BadRequest, GoogleAPICallError
        from google.cloud import bigquery

        if not self.active:
            raise ExecutionError("BigQuery read has been released")
        source = self.dataset.source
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
            labels={"application": "quollara"},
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
            return job.result(timeout=source.timeout, job_retry=None)
        except BadRequest as exc:
            raise SqlQueryError(f"bigquery rejected expression: {exc.message}") from exc
        except (GoogleAPICallError, TimeoutError) as exc:
            if job is not None:
                with suppress(GoogleAPICallError, TimeoutError):
                    job.cancel(timeout=source.timeout)
            raise ExecutionError(f"bigquery job failed: {exc}") from exc

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        return [dict(row.items()) for row in self._job(query)]

    def fetch(self, query: SqlQuery) -> pa.Table:
        unsupported = [
            field
            for field in self.schema
            if field.metadata and b"quollara:unsupported" in field.metadata
        ]
        if unsupported:
            raise ExecutionError(
                "cannot export unsupported BigQuery logical types: "
                + ", ".join(field.name for field in unsupported)
            )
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
        raise SourceError("install quollara[bigquery] to read BigQuery tables") from exc
    source = dataset.source
    client = source.client
    owned = client is None
    relation = None
    try:
        if owned:
            client = bigquery.Client(project=source.project, location=source.location)
        before = client.get_table(dataset.table_id, timeout=source.timeout)
        if (
            before.table_type != "TABLE"
            or before.external_data_configuration is not None
        ):
            raise ValueError("BigQuery source accepts native tables only")
        schema = declared_schema([field.to_api_repr() for field in before.schema])
        unknown = set(dataset.order_by) - set(schema.names)
        if unknown:
            raise ValueError(f"order_by columns not found: {sorted(unknown)}")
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
            raise ValueError(
                "BigQuery table changed while acquiring its declared schema; "
                "retry the run"
            )
        relation.snapshot = SnapshotInfo(
            source=f"bigquery://{dataset.table_id}",
            taken_at=datetime.now(UTC),
            modified_at=before.modified,
            details={
                "consistency": "native table as of a server timestamp",
                "read_at": read_at.isoformat(),
                "table_etag": before.etag,
                "location": relation.location or "inferred",
                "ordering": ", ".join(dataset.order_by) or "run-local arbitrary order",
            },
        )
    except Exception as exc:
        if owned and client is not None:
            client.close()
        if isinstance(exc, SourceError):
            raise  # the condition's, already worded for the result
        raise SourceError(f"could not read dataset {dataset.name!r}: {exc}") from exc
    try:
        yield relation
    finally:
        relation.close()
        if owned:
            client.close()
