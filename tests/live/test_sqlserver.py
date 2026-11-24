"""SQL Server lifecycle, evidence and failure isolation against a real server."""

import mssql_python
import pytest
from support import large_suite
from support.json_columns import check_unreadable
from support.large_suite import failing_rows_differ
from support.sources import table_columns
from support.sqlserver import native_table
from support.sqlserver import sqlserver_connection_string as sqlserver_connection_string

import quollara as qa
from quollara.core import ir, typecheck
from quollara.core.errors import ExecutionError
from quollara.core.runtime import Plan
from quollara.core.sql import SqlQuery
from quollara.runtimes.sqlserver import SQLServerRuntime

pytestmark = pytest.mark.sqlserver


# The large suite's columns (support.large_suite).
LARGE_SUITE_COLUMNS = (
    "rid int, a int, b int, c nvarchar(10), d nvarchar(10), e date, f date, "
    "g numeric(12,2), h numeric(12,2), i numeric(12,2)"
)


class TestSQLServer:
    def test_a_large_suite_returns_the_same_failing_rows_as_polars(
        self, sqlserver_connection_string: str
    ) -> None:
        with native_table(
            sqlserver_connection_string,
            LARGE_SUITE_COLUMNS,
            large_suite.ROWS,
            order_by=["rid"],
        ) as table:
            assert failing_rows_differ(table, SQLServerRuntime()) == []

    def test_provenance_reports_the_engine_and_preserves_unknown_data_time(
        self, sqlserver_connection_string: str
    ) -> None:
        with native_table(
            sqlserver_connection_string, "id int", [(1,), (2,)]
        ) as dataset:
            result = qa.run(
                qa.Suite(
                    "provenance", dataset=dataset, checks=[qa.rules.NotNull("id")]
                ),
                runtime=SQLServerRuntime(),
            )

        assert result.status is qa.Status.PASSED
        assert result.source is not None
        snapshot = result.source
        assert snapshot.kind is qa.SourceKind.TABLE
        assert snapshot.consistency is qa.Consistency.TRANSACTION
        assert snapshot.data_as_of is None
        assert snapshot.engine_version is not None
        assert snapshot.engine_version.split(".")[0] in {"15", "16"}
        assert snapshot.fingerprint is None
        assert "consistency" not in snapshot.details
        assert "server_major_version" not in snapshot.details
        assert table_columns(result) == [("id", "int32")]

    def test_server_numeric_errors_leave_unrelated_metrics_available(
        self, sqlserver_connection_string: str
    ) -> None:
        with (
            native_table(
                sqlserver_connection_string,
                "id int, f float, d decimal(38,0)",
                [(1, 1e308, 1)],
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            plan = Plan(
                {
                    "rows": ir.row_count(),
                    "float_overflow": ir.maximum(ir.col("f") + ir.col("f")),
                    "wide_decimal": ir.maximum(ir.col("d") + ir.col("d")),
                }
            )
            checked = typecheck.check_plan(plan, execution.schema)
            result = checked.completed(execution.compute(checked.plan))
            assert result.values == {"rows": 1}
            assert set(result.errors) == {"float_overflow", "wide_decimal"}

    def test_exact_unicode_evidence_preserves_identical_source_rows(
        self, sqlserver_connection_string: str
    ) -> None:
        rows = [(1, "😀\x00 "), (1, "😀\x00 "), (2, "é")]
        with (
            native_table(
                sqlserver_connection_string, "id int, s nvarchar(max)", rows
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            result = execution.compute(
                Plan(
                    {},
                    failing_rows={
                        "all": ir.lit(True),
                        "duplicates": ir.is_duplicated(ir.col("s")),
                    },
                )
            )
            assert result.errors == {}
            assert result.failing_rows is not None
            evidence = result.failing_rows.materialize()
            assert evidence.rows.to_pylist() == [{"id": i, "s": s} for i, s in rows]
            assert evidence.indices["all"].to_pylist() == [0, 1, 2]
            assert evidence.indices["duplicates"].to_pylist() == [0, 1]

    @pytest.mark.parametrize("rows", [1, 2])
    def test_text_that_is_not_unicode_is_an_invalid_value(
        self, sqlserver_connection_string: str, rows: int
    ) -> None:
        with native_table(
            sqlserver_connection_string,
            "id int, s nvarchar(max)",
            [(0, None), (1, "ok")],
        ) as dataset:
            writer = mssql_python.connect(sqlserver_connection_string)
            writer.autocommit = True
            cursor = writer.cursor()
            try:
                # A lone surrogate, as N'Bo' + NCHAR(55296) writes.
                cursor.execute(
                    f"UPDATE dbo.[{dataset.table_name}] "
                    "SET s=N'Bo' + NCHAR(55296) "
                    f"WHERE id < {rows}"
                )
            finally:
                cursor.close()
                writer.close()
            failures = qa.FailingRows()
            result = qa.run(
                qa.Suite(
                    "unicode",
                    dataset=dataset,
                    checks=[qa.rules.NotNull("s"), qa.rules.Between("id", low=1)],
                ),
                runtime=SQLServerRuntime(),
                failing_rows=failures,
            )
            assert result.error is None
            not_null, between = result.checks
            # The column stays usable: only the rows with such text are invalid.
            assert (not_null.passing, not_null.invalid) == (2 - rows, rows)
            assert not_null.invalid_columns == ("s",)
            assert between.status is qa.Status.FAILED
            [warning] = result.warnings
            assert warning.details == {
                "column": "s",
                "invalid": rows,
                "values": 2,
                "expected": "valid Unicode",
            }
            # Such text cannot be held as text, so it is transferred missing.
            assert failures.invalid(not_null).column("s").to_pylist() == [None] * rows

    def test_invalid_unicode_outside_a_suite_where_leaves_the_column_readable(
        self, sqlserver_connection_string: str
    ) -> None:
        with native_table(
            sqlserver_connection_string,
            "id int, s nvarchar(max)",
            [(0, None), (1, "ok"), (2, None)],
        ) as dataset:
            writer = mssql_python.connect(sqlserver_connection_string)
            writer.autocommit = True
            cursor = writer.cursor()
            try:
                cursor.execute(
                    f"UPDATE dbo.[{dataset.table_name}] "
                    "SET s=CONVERT(nvarchar(max), 0x00D8) WHERE id=0"
                )
            finally:
                cursor.close()
                writer.close()
            failures = qa.FailingRows()
            result = qa.run(
                qa.Suite(
                    "unicode",
                    dataset=dataset,
                    where=ir.col("id").ge(1),
                    checks=[qa.rules.NotNull("s")],
                ),
                runtime=SQLServerRuntime(),
                failing_rows=failures,
            )
            assert result.warnings == ()
            assert (result.row_count, result.checks[0].failing) == (2, 1)
            assert failures.all().column("id").to_pylist() == [2]

    @pytest.mark.parametrize("limit", [None, 0, 1])
    def test_evidence_is_same_read_with_scopes_duplicates_and_limits(
        self, sqlserver_connection_string: str, limit: int | None
    ) -> None:
        with native_table(
            sqlserver_connection_string,
            "id int, s nvarchar(40), active bit",
            [
                (1, "A", True),
                (2, "A", False),
                (3, "B", True),
                (4, "B", True),
                (5, None, True),
            ],
        ) as dataset:
            failures = qa.FailingRows(limit=limit)
            checks = [
                qa.rules.Unique("s"),
                qa.rules.Unique("s", name="active", where=ir.col("active")),
                qa.rules.NotNull("s"),
            ]
            result = qa.run(
                qa.Suite("native", dataset=dataset, checks=checks),
                runtime=SQLServerRuntime(),
                failing_rows=failures,
            )
            assert result.error is None
            assert failures.run_id == result.run_id
            assert [c.failing for c in result.checks] == [4, 2, 1]
            assert [failures.for_check(c).num_rows for c in result.checks] == (
                [4, 2, 1] if limit is None else [limit] * 3
            )
            assert failures.all().num_rows == (5 if limit is None else 3 * limit)

    def test_updates_after_acquisition_do_not_change_metrics_or_evidence(
        self, sqlserver_connection_string: str
    ) -> None:
        with native_table(
            sqlserver_connection_string, "id int, n bigint", [(1, 1), (2, 1)]
        ) as dataset:
            with SQLServerRuntime().bind(dataset) as execution:
                writer = mssql_python.connect(sqlserver_connection_string)
                writer.autocommit = True
                cursor = writer.cursor()
                cursor.execute(f"UPDATE dbo.[{dataset.table_name}] SET n=2 WHERE id=1")
                cursor.close()
                writer.close()
                result = execution.compute(
                    Plan(
                        {"dups": ir.count_where(ir.is_duplicated(ir.col("n")))},
                        failing_rows={"rows": ir.col("n").eq(1)},
                    )
                )
                assert result.values == {"dups": 2}
                assert result.failing_rows is not None
                assert result.failing_rows.materialize().rows["n"].to_pylist() == [1, 1]
            with pytest.raises(ExecutionError, match="released"):
                result.failing_rows.materialize()

    def test_a_column_quollara_cannot_read(
        self, sqlserver_connection_string: str
    ) -> None:
        # SQL Server has no JSON type before 2025; xml is one it cannot read.
        rows = [(i, f"<shape n='{i}'/>") for i in range(1, 4)]
        with native_table(
            sqlserver_connection_string, "id bigint, shape xml", rows
        ) as table:
            check_unreadable(table, SQLServerRuntime(), "xml")

    def test_unsupported_and_overflow_checks_leave_other_keys_running(
        self, sqlserver_connection_string: str
    ) -> None:
        with (
            native_table(
                sqlserver_connection_string,
                "id int, n bigint, s nvarchar(40), precise datetime2(7)",
                [(1, 2**63 - 1, "a", "2024-01-01T00:00:00.0000001")],
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            plan = Plan(
                {
                    "rows": ir.row_count(),
                    "overflow": ir.maximum(ir.col("n") + 1),
                    "regex": ir.count_where(ir.col("s").matches("a")),
                    "precision": ir.minimum(ir.col("precise")),
                }
            )
            checked = typecheck.check_plan(plan, execution.schema)
            result = checked.completed(execution.compute(checked.plan))
            assert result.values == {"rows": 1}
            assert set(result.errors) == {"overflow", "regex", "precision"}
            assert (
                str(result.errors["overflow"]) == "add result does not fit signed Int64"
            )

    def test_quoted_identifiers_and_parameter_values_are_literal(
        self, sqlserver_connection_string: str
    ) -> None:
        value = "'; DROP TABLE dbo.anything; --"
        with (
            native_table(
                sqlserver_connection_string,
                "id int, [a]]b] nvarchar(100), [_SQL_VALUE] int",
                [(1, value, 1)],
            ) as dataset,
            SQLServerRuntime().bind(dataset) as execution,
        ):
            result = execution.compute(
                Plan(
                    {
                        "match": ir.count_where(ir.col("a]b").eq(value)),
                        "rows": ir.row_count(),
                    }
                )
            )
            assert result.errors == {}
            assert result.values == {"match": 1, "rows": 1}

    def test_rejected_query_does_not_destroy_the_held_read(
        self, sqlserver_connection_string: str
    ) -> None:
        from quollara.core.sql import SqlQueryError

        with (
            native_table(sqlserver_connection_string, "id int", [(1,)]) as dataset,
            dataset.open_sql() as relation,
        ):
            with pytest.raises(SqlQueryError):
                relation.query(
                    SqlQuery("SELECT nonexistent FROM " + relation.source.text)
                )
            assert relation.query(
                SqlQuery("SELECT COUNT_BIG(*) AS n FROM " + relation.source.text)
            ) == [{"n": 1}]

    def test_a_run_records_no_engine_jobs_since_the_driver_gives_no_ids(
        self, sqlserver_connection_string: str
    ) -> None:
        with native_table(sqlserver_connection_string, "id int", [(1,)]) as dataset:
            result = qa.run(
                qa.Suite("links", dataset=dataset, checks=[qa.rules.NotNull("id")]),
                runtime=SQLServerRuntime(),
                labels={"pipeline": "daily"},
            )

        assert result.status is qa.Status.PASSED
        assert result.labels == {"pipeline": "daily"}
        assert result.engine_jobs == ()
