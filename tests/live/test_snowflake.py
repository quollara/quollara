"""Snowflake paths a run takes, on a real account: what the engine contract
(tests/conformance/test_contract.py) does not show. Billed: four tests.

Set the QUOLLARA_SNOWFLAKE_* settings (see tests/support/snowflake.py).
"""

from collections.abc import Callable
from typing import Any

import pytest
from support.json_columns import check_json, check_unreadable
from support.snowflake import native_table, quote
from support.snowflake import snowflake_connect as snowflake_connect

import quollara as qa
from quollara.core import ir
from quollara.core.errors import ErrorType
from quollara.core.runtime import Plan
from quollara.runtimes.snowflake import SnowflakeRuntime

pytestmark = pytest.mark.snowflake

ROWS = [(1, "A"), (2, None), (3, "C")]


class TestSnowflake:
    def test_a_run_reads_one_moment_while_others_load(
        self, snowflake_connect: Callable[[], Any]
    ) -> None:
        with (
            native_table(
                snowflake_connect,
                '"ID" NUMBER(19,0), "CODE" TEXT',
                ROWS,
                order_by=["ID"],
            ) as table,
            SnowflakeRuntime().bind(table) as execution,
        ):
            other = snowflake_connect()
            try:
                other.cursor().execute(
                    f"INSERT INTO {quote(table.table_name)} VALUES (4, NULL)"
                )
            finally:
                other.close()
            result = execution.compute(
                Plan(metrics={"missing": ir.count_where(ir.col("CODE").is_null())})
            )

        assert result.row_count == 3
        assert result.values == {"missing": 1}
        snapshot = execution.source
        assert snapshot.consistency is qa.Consistency.TIME_TRAVEL
        assert snapshot.data_as_of is not None
        assert snapshot.details["statement"]
        # The table's last change, as of the moment read: before the insert.
        assert snapshot.modified_at is not None
        assert snapshot.modified_at <= snapshot.data_as_of

    def test_a_run_records_each_of_snowflakes_query_ids(
        self, snowflake_connect: Callable[[], Any]
    ) -> None:
        with native_table(
            snowflake_connect, '"ID" NUMBER(19,0), "CODE" TEXT', ROWS
        ) as table:
            result = qa.run(
                qa.Suite("codes", dataset=table, checks=[qa.rules.NotNull("CODE")]),
                runtime=SnowflakeRuntime(),
                failing_rows=qa.FailingRows(),
            )
            ids = ", ".join(f"'{job.job_id}'" for job in result.engine_jobs)
            reader = snowflake_connect()
            try:
                cursor = reader.cursor()
                cursor.execute(
                    "SELECT QUERY_ID FROM TABLE(INFORMATION_SCHEMA.QUERY_HISTORY("
                    f"RESULT_LIMIT => 10000)) WHERE QUERY_ID IN ({ids})"
                )
                found = {row[0] for row in cursor.fetchall()}
            finally:
                reader.close()

        assert result.status is qa.Status.FAILED
        # Every ID is one of Snowflake's queries, each recorded once.
        assert len(found) == len(result.engine_jobs)
        assert {job.step for job in result.engine_jobs} == {
            qa.Step.READ,
            qa.Step.COMPUTE,
            qa.Step.LOAD_FAILING_ROWS,
        }

    def test_a_view_is_refused_saying_why(
        self, snowflake_connect: Callable[[], Any]
    ) -> None:
        with native_table(snowflake_connect, '"ID" NUMBER(19,0)', [(1,)]) as table:
            view = f"{table.table_name}_VIEW"
            connection = snowflake_connect()
            try:
                connection.cursor().execute(
                    f"CREATE VIEW {quote(view)} AS SELECT * FROM "
                    f"{quote(table.table_name)}"
                )
                result = qa.run(
                    qa.Suite(
                        "view",
                        dataset=qa.sources.Snowflake(connect=snowflake_connect).table(
                            view
                        ),
                        checks=[qa.rules.NotNull("ID")],
                    ),
                    runtime=SnowflakeRuntime(),
                )
            finally:
                connection.cursor().execute(f"DROP VIEW IF EXISTS {quote(view)}")
                connection.close()

        assert result.status is qa.Status.ERROR
        assert result.error is not None
        assert result.error.type is ErrorType.NOT_SUPPORTED
        assert "without Time Travel" in result.error.message

    def test_json_and_a_column_quollara_cannot_read(
        self, snowflake_connect: Callable[[], Any]
    ) -> None:
        # Quoted, so the names keep the case the shared checks use.
        declaration = '"id" NUMBER(19,0), "payload" VARIANT, "shape" GEOGRAPHY'
        with native_table(snowflake_connect, declaration, [], order_by=["id"]) as table:
            # PARSE_JSON cannot be in VALUES, so the rows come from a SELECT.
            connection = snowflake_connect()
            try:
                connection.cursor().execute(
                    f"INSERT INTO {quote(table.table_name)} "
                    'SELECT 1, PARSE_JSON(\'{"b": 1, "a": 2}\'), '
                    "TO_GEOGRAPHY('POINT(1 1)') UNION ALL "
                    "SELECT 2, NULL, TO_GEOGRAPHY('POINT(2 2)') UNION ALL "
                    "SELECT 3, PARSE_JSON('null'), TO_GEOGRAPHY('POINT(3 3)')"
                )
            finally:
                connection.close()

            check_json(table, SnowflakeRuntime())
            check_unreadable(table, SnowflakeRuntime(), "GEOGRAPHY")

    def test_a_missing_table_is_not_there(
        self, snowflake_connect: Callable[[], Any]
    ) -> None:
        result = qa.run(
            qa.Suite(
                "missing",
                dataset=qa.sources.Snowflake(connect=snowflake_connect).table(
                    "NO_SUCH_TABLE"
                ),
                delivery=qa.Delivery(availability=qa.delivery.Table()),
                checks=[],
            ),
            runtime=SnowflakeRuntime(),
        )

        assert result.delivery is not None
        assert result.delivery.availability.message is not None
        assert result.delivery.availability.message.endswith(".NO_SUCH_TABLE")
