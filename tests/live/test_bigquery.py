"""Live native-table checks; set QUOLLARA_BIGQUERY_PROJECT to opt in."""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal

import pyarrow as pa
import pytest
from google.cloud import bigquery
from support.bigquery import native_table as native_table
from support.json_columns import check_json, check_unreadable
from support.sources import table_columns

import quollara as qa
from quollara.core import ir, typecheck
from quollara.core.runtime import Plan
from quollara.runtimes.bigquery import BigQueryRuntime
from quollara.sources.bigquery import BigQueryTable

pytestmark = pytest.mark.bigquery


class TestBigQuery:
    def test_bound_read_and_evidence_ignore_later_source_changes(
        self, native_table: BigQueryTable
    ) -> None:
        client = native_table.source.client
        config = bigquery.QueryJobConfig(maximum_bytes_billed=50 * 1024**2)
        try:
            with BigQueryRuntime().bind(native_table) as execution:
                client.query(
                    f"INSERT INTO `{native_table.table_id}` (id, sku) "
                    "VALUES (5, 'later')",
                    job_config=config,
                ).result(timeout=60)
                result = execution.compute(
                    Plan({"rows": ir.row_count()}, failing_rows={"all": ir.lit(True)})
                )
                assert result.values == {"rows": 4}
                assert result.failing_rows is not None
                rows = result.failing_rows.materialize().for_check("all")
                assert rows.column("id").to_pylist() == [1, 2, 3, 4]
        finally:
            client.query(
                f"DELETE FROM `{native_table.table_id}` WHERE id = 5", job_config=config
            ).result(timeout=60)

    def test_portable_metrics_and_error_isolation(
        self, native_table: BigQueryTable
    ) -> None:
        c = ir.col
        paid = c("status").eq("paid")
        added = c("n") + c("other")
        plan = Plan(
            metrics={
                "rows": ir.row_count(),
                "amounts": ir.count(c("amount")),
                "unique": ir.n_unique(c("sku")),
                "duplicates": ir.count_where(ir.is_duplicated(c("sku"))),
                "paid_duplicates": ir.count_where(ir.is_duplicated(c("sku"))),
                "nan_duplicates": ir.count_where(ir.is_duplicated(c("f"))),
                "near": ir.count_where(c("f").near(c("f"), within=0)),
                "minimum": ir.minimum(c("f")),
                "maximum": ir.maximum(c("f")),
                "mean": ir.mean(c("g")),
                "dates": ir.count_where(c("dates").is_valid_date()),
                "regex": ir.count_where(c("sku").matches("^[AB]$")),
                "length": ir.maximum(c("sku").str_len()),
                "empty_membership": ir.count_where(c("f").is_in([]).is_null()),
                "boolean_null": ir.count_where((c("active") & ~c("active")).is_null()),
                "constant_count": ir.count(ir.lit(1)),
                "constant_duplicates": ir.count_where(ir.is_duplicated(ir.lit(1))),
                "nested_duplicates": ir.count_where(
                    ir.is_duplicated(ir.is_duplicated(c("sku")))
                ),
                "decimal_add": ir.count_where(
                    (c("amount") + c("amount")).ge(Decimal("2.20"))
                ),
                "float_add": ir.count_where((c("g") + c("g")).eq(float("inf"))),
                "overflow": ir.count_where(added.gt(0)),
                "safe_subset": ir.count_where(added.gt(0)),
                "zero_true": ir.maximum(ir.count_true()),
            },
            failing_rows={"overflow_rows": added.gt(0)},
            failing_rows_limit=0,
            scopes={"paid_duplicates": paid, "safe_subset": c("n").lt(2**63 - 1)},
        )
        with BigQueryRuntime().bind(native_table) as execution:
            assert execution.schema.field("amount").type == pa.decimal128(10, 2)
            checked = typecheck.check_plan(plan, execution.schema)
            result = checked.completed(execution.compute(checked.plan))
            assert set(result.errors) == {"overflow", "overflow_rows"}, result.errors
            assert {str(error) for error in result.errors.values()} == {
                "add result does not fit signed Int64"
            }
            expected = {
                "rows": 4,
                "amounts": 3,
                "unique": 2,
                "duplicates": 4,
                "paid_duplicates": 2,
                "nan_duplicates": 2,
                "near": 3,
                "dates": 1,
                "regex": 4,
                "length": 1,
                "empty_membership": 1,
                "boolean_null": 1,
                "constant_count": 4,
                "constant_duplicates": 4,
                "nested_duplicates": 4,
                "decimal_add": 3,
                "float_add": 2,
                "safe_subset": 2,
                "zero_true": 0,
            }
            for key, value in expected.items():
                assert result.values[key] == value, (key, result.values)
            assert result.values["minimum"] == -math.inf
            assert math.isnan(result.values["maximum"])
            assert math.isclose(result.values["mean"], 2.5e307, rel_tol=1e-15)

    @pytest.mark.parametrize("limit", [None, 1, 0])
    def test_captures_keep_schema_and_check_membership(
        self, native_table: BigQueryTable, limit: int | None
    ) -> None:
        suite = qa.Suite(
            "native",
            dataset=native_table,
            checks=[
                qa.rules.NotNull("amount", mostly=0.75),
                qa.rules.Unique("sku"),
                qa.rules.Satisfies(ir.col("active")),
            ],
        )
        failures = qa.FailingRows(limit=limit)
        result = qa.run(suite, runtime=BigQueryRuntime(), failing_rows=failures)
        assert result.error is None, result.error
        assert result.source is not None
        assert result.source.kind is qa.SourceKind.TABLE
        assert result.source.data_as_of is not None
        assert result.source.data_as_of.utcoffset() is not None
        assert result.source.fingerprint_kind is qa.FingerprintKind.ETAG
        assert result.source.fingerprint
        assert result.source.fingerprint_covers is qa.FingerprintCovers.TABLE_METADATA
        assert result.source.consistency is qa.Consistency.TIME_TRAVEL
        assert result.source.engine_version is None
        columns = dict(table_columns(result))
        assert list(columns)[:5] == ["id", "sku", "status", "active", "n"]
        assert (columns["amount"], columns["created"]) == (
            "decimal128(10, 2)",
            "date32[day]",
        )
        assert (
            not {"consistency", "read_at", "table_etag"} & result.source.details.keys()
        )
        assert failures.run_id == result.run_id
        assert [check.status for check in result.checks] == [
            qa.Status.PASSED,
            qa.Status.FAILED,
            qa.Status.FAILED,
        ]
        assert [check.failing for check in result.checks] == [1, 4, 2]
        assert [failures.for_check(check).num_rows for check in result.checks] == (
            [1, 4, 2] if limit is None else [limit] * 3
        )
        assert failures.all().num_rows == (4 if limit is None else limit * 2)
        assert failures.for_check(suite.checks[0]).schema.field(
            "amount"
        ).type == pa.decimal128(10, 2)
        if limit is None:
            rows = failures.all().to_pylist()
            assert [row["id"] for row in rows] == [1, 2, 3, 4]
            assert rows[0]["failed_checks"] == ["unique:sku", "satisfies:active"]
            assert rows[2]["amount"] is None
            assert rows[0]["nested"] == {"label": "one"}
            assert rows[0]["tags"] == ["a"]

    def test_transfer_failure_preserves_completed_checks(
        self, native_table: BigQueryTable, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail_transfer(*args: object, **kwargs: object) -> pa.Table:
            raise ConnectionError("evidence transport unavailable")

        monkeypatch.setattr(
            "quollara.sources.bigquery._client._Relation.fetch", fail_transfer
        )
        suite = qa.Suite(
            "native",
            dataset=native_table,
            checks=[qa.rules.NotNull("amount", mostly=0.75)],
        )
        result = qa.run(suite, runtime=BigQueryRuntime(), failing_rows=qa.FailingRows())
        assert result.status is qa.Status.ERROR
        assert result.checks[0].status is qa.Status.PASSED
        assert result.checks[0].failing == 1
        # A message that is not a Quollara or source error can quote data, so
        # only its type is reported.
        assert result.error is not None
        assert result.error.step is qa.Step.LOAD_FAILING_ROWS
        assert result.error.cause == "ConnectionError"
        assert result.error.message.startswith(
            "Could not load the failing rows: BigQuery could not send them "
            "(ConnectionError)."
        )
        assert "evidence transport unavailable" not in result.error.message

    def test_the_record_names_each_job_and_each_job_names_the_run(
        self, native_table: BigQueryTable
    ) -> None:
        client = native_table.source.client
        suite = qa.Suite(
            "links", dataset=native_table, checks=[qa.rules.NotNull("amount")]
        )

        result = qa.run(
            suite,
            runtime=BigQueryRuntime(),
            failing_rows=qa.FailingRows(limit=1),
            labels={"pipeline": "daily"},
        )

        assert result.status is qa.Status.FAILED
        assert [job.step for job in result.engine_jobs] == [
            qa.Step.READ,
            qa.Step.COMPUTE,
            qa.Step.LOAD_FAILING_ROWS,
        ]
        for job in result.engine_jobs:
            ran = client.get_job(job.job_id, location=client.location)
            assert ran.labels == {
                "application": "quollara",
                "quollara_run_id": result.run_id,
            }

    def test_json_and_a_column_quollara_cannot_read(
        self, native_table: BigQueryTable
    ) -> None:
        client = native_table.source.client
        table_id = native_table.table_id + "_json"
        config = bigquery.QueryJobConfig(maximum_bytes_billed=50 * 1024**2)
        # Made from literal rows: the statement reads no table, so bills nothing.
        client.query(
            f"CREATE TABLE `{table_id}` OPTIONS(expiration_timestamp="
            "TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 1 DAY)) AS "
            'SELECT 1 AS id, JSON \'{"b": 1, "a": 2}\' AS payload, '
            "ST_GEOGPOINT(1, 1) AS shape UNION ALL "
            "SELECT 2, CAST(NULL AS JSON), ST_GEOGPOINT(2, 2) UNION ALL "
            "SELECT 3, JSON 'null', ST_GEOGPOINT(3, 3)",
            job_config=config,
        ).result(timeout=60)
        try:
            table = qa.sources.BigQuery(
                project=client.project,
                location=client.location,
                client=client,
                maximum_bytes_billed=50 * 1024**2,
            ).table(table_id, name="events", order_by=["id"])

            check_json(table, BigQueryRuntime())
            check_unreadable(table, BigQueryRuntime(), "GEOGRAPHY")
        finally:
            client.delete_table(table_id, not_found_ok=True)

    def test_a_suite_where_reads_a_table_that_requires_a_partition_filter(
        self, native_table: BigQueryTable
    ) -> None:
        client = native_table.source.client
        table_id = native_table.table_id + "_daily"
        config = bigquery.QueryJobConfig(maximum_bytes_billed=50 * 1024**2)
        # DDL and load jobs are free; only the checks' queries are billed.
        client.query(
            f"CREATE TABLE `{table_id}` (id INT64, day DATE) PARTITION BY day "
            "OPTIONS(require_partition_filter=TRUE, expiration_timestamp="
            "TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 1 DAY))",
            job_config=config,
        ).result(timeout=60)
        try:
            rows = [
                {"id": 1, "day": "2026-10-26"},
                {"id": 2, "day": "2026-10-27"},
                {"id": None, "day": "2026-10-27"},
            ]
            client.load_table_from_json(rows, table_id).result(timeout=120)
            daily = qa.sources.BigQuery(
                project=client.project,
                location=client.location,
                client=client,
                maximum_bytes_billed=50 * 1024**2,
            ).table(table_id, name="daily")
            checks = [qa.rules.NotNull("id")]

            whole = qa.run(
                qa.Suite("daily", dataset=daily, checks=checks),
                runtime=BigQueryRuntime(),
            )
            today = qa.run(
                qa.Suite(
                    "daily",
                    dataset=daily,
                    where=ir.col("day").eq(date(2026, 10, 27)),
                    checks=checks,
                ),
                runtime=BigQueryRuntime(),
            )

            # Without where=, BigQuery would refuse every query; the read
            # says so before any is sent.
            assert whole.status is qa.Status.ERROR
            assert whole.error is not None
            assert (whole.error.step, whole.error.type) == (
                qa.Step.READ,
                qa.ErrorType.INVALID_DEFINITION,
            )
            assert "requires a filter on its partitioning column 'day'" in (
                whole.error.message
            )
            assert today.error is None
            assert (today.row_count, today.where) == (2, "day is 2026-10-27")
            assert today.checks[0].failing == 1
        finally:
            client.delete_table(table_id, not_found_ok=True)
