"""PostgreSQL paths a run takes, on a real server: what the engine contract
(tests/conformance/test_contract.py) does not show.

Set QUOLLARA_POSTGRES_CONNINFO to a database where the user can create
tables.
"""

import threading
from datetime import date
from decimal import Decimal

import psycopg
import pyarrow as pa
import pytest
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
        # From the 0.1.0 acceptance test: past a dozen checks, two generated
        # names became one under PostgreSQL's 63-byte cut, and every failing
        # row was lost while every count was right.
        declaration = (
            "rid int, a int, b int, c text, d text, e date, f date, "
            "g numeric(12,2), h numeric(12,2), i numeric(12,2)"
        )
        rows = [
            (
                n,
                None if n % 7 == 0 else n,
                n % 13,
                "x" if n % 5 == 0 else "ok",
                "abc " if n % 9 == 0 else "abc",
                date.fromordinal(date(2026, 1, 1).toordinal() + n),
                date.fromordinal(date(2026, 1, 1).toordinal() + n % 40),
                Decimal(n),
                Decimal(n % 11),
                Decimal(n + n % 3),
            )
            for n in range(1, 301)
        ]
        checks = [
            qa.rules.NotNull("a"),
            qa.rules.Unique("b"),
            qa.rules.InSet("c", ["ok"]),
            qa.rules.NotInSet("c", ["x"]),
            qa.rules.Between("b", 0, 10),
            qa.rules.LengthBetween("d", 1, 3),
            qa.rules.ColumnsAscending(["f", "e"]),
            qa.rules.ColumnsEqual(["g", "i"]),
            qa.rules.SumEquals(["g", "h"], "i"),
            qa.rules.AllOrNone(["a", "c"]),
            qa.rules.Absent("a"),
            qa.rules.Between("g", 0, 100, name="g_range"),
            qa.rules.Between("h", 0, 5, name="h_range"),
            qa.rules.NotNull("rid", name="rid_present"),
            qa.rules.InSet("d", ["abc"], name="d_set"),
        ]
        with native_table(
            postgres_conninfo, declaration, rows, order_by=["rid"]
        ) as table:
            found = qa.FailingRows(limit=100)
            result = qa.run(
                qa.Suite("large", dataset=table, checks=checks),
                runtime=PostgreSQLRuntime(),
                failing_rows=found,
            )
        money = pa.decimal128(12, 2)
        types = [pa.int32()] * 3 + [pa.string()] * 2 + [pa.date32()] * 2 + [money] * 3
        names = ["rid", "a", "b", "c", "d", "e", "f", "g", "h", "i"]
        columns = [[row[index] for row in rows] for index in range(len(names))]
        data = pa.table(
            [
                pa.array(values, kind)
                for values, kind in zip(columns, types, strict=True)
            ],
            names=names,
        )
        expected = qa.FailingRows(limit=100)
        qa.run(
            qa.Suite("large", dataset=qa.sources.InMemory(data), checks=checks),
            failing_rows=expected,
        )

        assert result.error is None
        assert sum(c.failing or 0 for c in result.checks) > 0
        for check in result.checks:
            got = found.for_check(check.check_id).column("rid").to_pylist()
            want = expected.for_check(check.check_id).column("rid").to_pylist()
            assert got == want, check.check_id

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
