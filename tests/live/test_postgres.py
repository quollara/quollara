"""PostgreSQL paths a run takes, on a real server: what the engine contract
(tests/conformance/test_contract.py) does not show.

Set QUOLLARA_POSTGRES_CONNINFO to a database where the user can create
tables.
"""

import threading
from datetime import date

import psycopg
import pytest
from support import large_suite
from support.json_columns import PAYLOADS, check_json, check_unreadable
from support.large_suite import failing_rows_differ
from support.postgres import native_table
from support.postgres import postgres_conninfo as postgres_conninfo
from support.sources import table_columns

import quollara as qa
from quollara.core import ir
from quollara.core.errors import ErrorType
from quollara.core.runtime import Plan
from quollara.runtimes.postgres import PostgreSQLRuntime

pytestmark = pytest.mark.postgres

ROWS = [(1, "A", date(2026, 11, 12)), (2, None, date(2026, 11, 12))]
ROWS += [(3, "C", date(2026, 11, 13))]


# The large suite's columns (support.large_suite).
LARGE_SUITE_COLUMNS = (
    "rid int, a int, b int, c text, d text, e date, f date, "
    "g numeric(12,2), h numeric(12,2), i numeric(12,2)"
)


class TestPostgreSQL:
    def test_a_run_reads_one_snapshot_while_others_write(
        self, postgres_conninfo: str
    ) -> None:
        declaration = "id bigint, code text, file_date date"
        with native_table(
            postgres_conninfo, declaration, ROWS, order_by=["id"]
        ) as table:
            truncated = threading.Event()

            def meanwhile() -> None:
                # Another session adds rows, then tries to empty the table.
                with psycopg.connect(postgres_conninfo, autocommit=True) as other:
                    other.execute(
                        f"INSERT INTO public.{table.table_name} VALUES (4, NULL, NULL)"
                    )
                    other.execute("SET lock_timeout = '200ms'")
                    try:
                        other.execute(f"TRUNCATE public.{table.table_name}")
                    except psycopg.errors.LockNotAvailable:
                        truncated.set()

            with PostgreSQLRuntime().bind(table) as execution:
                worker = threading.Thread(target=meanwhile)
                worker.start()
                worker.join()
                result = execution.compute(
                    Plan(metrics={"missing": ir.count_where(ir.col("code").is_null())})
                )

            assert result.row_count == 3
            assert result.values == {"missing": 1}
            # The run's lock kept TRUNCATE from emptying the table under it.
            assert truncated.is_set()
            assert execution.source.consistency is qa.Consistency.TRANSACTION
            assert execution.source.engine_version is not None

    def test_failing_rows_and_a_delivery(self, postgres_conninfo: str) -> None:
        declaration = "id bigint, code text, file_date date"
        with native_table(
            postgres_conninfo, declaration, ROWS, order_by=["id"]
        ) as table:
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
                runtime=PostgreSQLRuntime(),
                failing_rows=rows,
            )

        assert result.status is qa.Status.FAILED
        assert result.row_count == 2
        assert result.checks[0].failing == 1
        assert table_columns(result) == [
            ("id", "int64"),
            ("code", "string"),
            ("file_date", "date32[day]"),
        ]
        assert rows.for_check("not_null:code").column("id").to_pylist() == [2]

    def test_a_large_suite_returns_the_same_failing_rows_as_polars(
        self, postgres_conninfo: str
    ) -> None:
        with native_table(
            postgres_conninfo, LARGE_SUITE_COLUMNS, large_suite.ROWS, order_by=["rid"]
        ) as table:
            assert failing_rows_differ(table, PostgreSQLRuntime()) == []

    @pytest.mark.parametrize("json_type", ["json", "jsonb"])
    def test_json_and_a_column_quollara_cannot_read(
        self, postgres_conninfo: str, json_type: str
    ) -> None:
        declaration = f"id bigint, payload {json_type}, shape int4[]"
        rows = [(i, payload, [i]) for i, payload in enumerate(PAYLOADS, start=1)]
        with native_table(
            postgres_conninfo, declaration, rows, order_by=["id"]
        ) as table:
            check_json(table, PostgreSQLRuntime())
            check_unreadable(table, PostgreSQLRuntime(), "int4[]")

    def test_a_missing_table_is_not_there(self, postgres_conninfo: str) -> None:
        missing = qa.sources.PostgreSQL(postgres_conninfo).table("no_such_table")

        result = qa.run(
            qa.Suite(
                "missing",
                dataset=missing,
                delivery=qa.Delivery(availability=qa.delivery.Table()),
                checks=[],
            ),
            runtime=PostgreSQLRuntime(),
        )

        assert result.status is qa.Status.FAILED
        assert result.delivery is not None
        assert result.delivery.availability.message == "no table public.no_such_table"

    def test_a_wrong_password_is_refused(self, postgres_conninfo: str) -> None:
        wrong = psycopg.conninfo.make_conninfo(postgres_conninfo, password="wrong")

        result = qa.run(
            qa.Suite(
                "refused",
                dataset=qa.sources.PostgreSQL(wrong).table("t"),
                checks=[],
            ),
            runtime=PostgreSQLRuntime(),
        )

        assert result.status is qa.Status.ERROR
        assert result.error is not None
        assert result.error.type is ErrorType.PERMISSION_DENIED
        assert "wrong" not in result.error.message
