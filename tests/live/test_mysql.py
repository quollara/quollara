"""MySQL paths a run takes, on a real server: what the engine contract
(tests/conformance/test_contract.py) does not show.

Set QUOLLARA_MYSQL_URL to ``mysql://user:password@host:port/database``,
for a user who can create tables in the database.
"""

import threading
from datetime import date

import pytest
from support import large_suite
from support.json_columns import PAYLOADS, check_json, check_unreadable
from support.large_suite import failing_rows_differ
from support.mysql import connect, native_table
from support.mysql import mysql_url as mysql_url
from support.sources import table_columns

import quollara as qa
from quollara.core import ir
from quollara.core.errors import ErrorType
from quollara.core.runtime import Plan
from quollara.runtimes.mysql import MySQLRuntime

pytestmark = pytest.mark.mysql

DECLARATION = "id BIGINT, code VARCHAR(8), file_date DATE"
ROWS = [(1, "A", date(2026, 11, 12)), (2, None, date(2026, 11, 12))]
ROWS += [(3, "C", date(2026, 11, 13))]


# The large suite's columns (support.large_suite).
LARGE_SUITE_COLUMNS = (
    "rid int, a int, b int, c text, d text, e date, f date, "
    "g numeric(12,2), h numeric(12,2), i numeric(12,2)"
)


class TestMySQL:
    def test_json_and_a_column_quollara_cannot_read(self, mysql_url: str) -> None:
        declaration = "id bigint, payload json, shape enum('a','b')"
        rows = [(i, payload, "a") for i, payload in enumerate(PAYLOADS, start=1)]
        with native_table(mysql_url, declaration, rows, order_by=["id"]) as table:
            check_json(table, MySQLRuntime())
            check_unreadable(table, MySQLRuntime(), "enum('a','b')")

    def test_a_run_reads_one_snapshot_while_others_write(self, mysql_url: str) -> None:
        with native_table(mysql_url, DECLARATION, ROWS, order_by=["id"]) as table:
            blocked = threading.Event()

            def meanwhile() -> None:
                other = connect(mysql_url)
                try:
                    with other.cursor() as cursor:
                        cursor.execute(
                            f"INSERT INTO `{table.table_name}` VALUES (4, NULL, NULL)"
                        )
                        cursor.execute("SET SESSION lock_wait_timeout = 1")
                        try:
                            cursor.execute(f"TRUNCATE TABLE `{table.table_name}`")
                        except Exception:
                            blocked.set()
                finally:
                    other.close()

            with MySQLRuntime().bind(table) as execution:
                worker = threading.Thread(target=meanwhile)
                worker.start()
                worker.join()
                result = execution.compute(
                    Plan(metrics={"missing": ir.count_where(ir.col("code").is_null())})
                )

            assert result.row_count == 3
            assert result.values == {"missing": 1}
            # The run's metadata lock kept TRUNCATE from emptying the table.
            assert blocked.is_set()
            assert execution.source.consistency is qa.Consistency.TRANSACTION

    def test_failing_rows_and_a_delivery(self, mysql_url: str) -> None:
        with native_table(mysql_url, DECLARATION, ROWS, order_by=["id"]) as table:
            rows = qa.FailingRows(limit=10)
            result = qa.run(
                qa.Suite(
                    "codes",
                    dataset=table,
                    delivery=qa.Delivery(
                        availability=qa.delivery.TablePartition(
                            file_date=date(2026, 11, 12)
                        )
                    ),
                    checks=[qa.rules.NotNull("code")],
                ),
                runtime=MySQLRuntime(),
                failing_rows=rows,
            )

        assert result.status is qa.Status.FAILED
        assert result.row_count == 2
        assert rows.for_check("not_null:code").column("id").to_pylist() == [2]
        assert table_columns(result) == [
            ("id", "int64"),
            ("code", "string"),
            ("file_date", "date32[day]"),
        ]

    def test_a_large_suite_returns_the_same_failing_rows_as_polars(
        self, mysql_url: str
    ) -> None:
        with native_table(
            mysql_url, LARGE_SUITE_COLUMNS, large_suite.ROWS, order_by=["rid"]
        ) as table:
            assert failing_rows_differ(table, MySQLRuntime()) == []

    def test_a_missing_table_is_not_there(self, mysql_url: str) -> None:
        result = qa.run(
            qa.Suite(
                "missing",
                dataset=qa.sources.MySQL(mysql_url).table("no_such_table"),
                delivery=qa.Delivery(availability=qa.delivery.Table()),
                checks=[],
            ),
            runtime=MySQLRuntime(),
        )

        assert result.delivery is not None
        message = result.delivery.availability.message
        assert message is not None
        assert message.endswith(".no_such_table")

    def test_a_wrong_password_is_refused(self, mysql_url: str) -> None:
        user, _, rest = mysql_url.partition("://")[2].partition("@")
        wrong = f"mysql://{user.split(':')[0]}:wrong@{rest}"

        result = qa.run(
            qa.Suite("refused", dataset=qa.sources.MySQL(wrong).table("t"), checks=[]),
            runtime=MySQLRuntime(),
        )

        assert result.status is qa.Status.ERROR
        assert result.error is not None
        assert result.error.type is ErrorType.PERMISSION_DENIED
        assert "wrong" not in result.error.message
