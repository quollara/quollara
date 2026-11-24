"""Real Trino lifecycle, isolation, evidence and failure behavior."""

import os
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from support.json_columns import PAYLOADS, check_json, check_unreadable
from support.sources import table_columns
from support.trino import native_table
from support.trino import trino_connect as trino_connect

import quollara as qa
from quollara.core import ir, typecheck
from quollara.core.errors import ExecutionError
from quollara.core.runtime import Plan
from quollara.core.sql import SqlQuery, SqlQueryError
from quollara.runtimes.trino import TrinoRuntime
from quollara.sources.trino import Trino

pytestmark = pytest.mark.trino


class TestTrinoRuntime:
    def test_working_copy_keeps_counts_and_evidence_stable_after_source_changes(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        with native_table(
            trino_connect, "id bigint, n bigint", [(1, 1), (2, 1)], order_by=["id"]
        ) as dataset:
            with TrinoRuntime().bind(dataset) as execution:
                with trino_connect() as writer:
                    writer.cursor().execute(
                        f"INSERT INTO memory.quollara_tests.{dataset.path[-1]} "
                        "VALUES (3, 1)"
                    ).fetchall()
                result = execution.compute(
                    Plan(
                        {"duplicates": ir.count_where(ir.is_duplicated(ir.col("n")))},
                        failing_rows={"rows": ir.col("n").eq(1)},
                    )
                )
                assert result.row_count == 2
                assert result.values == {"duplicates": 2}
                assert result.failing_rows is not None
                assert result.failing_rows.materialize().rows["id"].to_pylist() == [
                    1,
                    2,
                ]
                held = execution.source.details["working_table"]
                assert execution.source.kind is qa.SourceKind.TABLE
                assert execution.source.consistency is qa.Consistency.WORKING_COPY
                assert execution.source.data_as_of is not None
                assert execution.source.engine_version is not None
                assert execution.source.fingerprint is None
            with pytest.raises(ExecutionError, match="released"):
                result.failing_rows.materialize()
            with trino_connect() as reader:
                rows = (
                    reader.cursor()
                    .execute("SHOW TABLES FROM memory.quollara_work")
                    .fetchall()
                )
                assert held.rsplit(".", 1)[-1] not in {r[0] for r in rows}

    @pytest.mark.parametrize(
        "setting", ["QUOLLARA_TRINO_ICEBERG_CATALOG", "QUOLLARA_TRINO_DELTA_CATALOG"]
    )
    def test_versioned_tables_are_read_in_place_at_one_version(
        self, trino_connect: Callable[[], Any], setting: str
    ) -> None:
        catalog = os.environ.get(setting)
        if not catalog:
            pytest.skip(f"set {setting} for pinned-version tests")
        table = f"{catalog}.quollara_tests.test_{uuid.uuid4().hex}"
        with trino_connect() as connection:
            cursor = connection.cursor()
            cursor.execute(
                f"CREATE SCHEMA IF NOT EXISTS {catalog}.quollara_tests"
            ).fetchall()
            cursor.execute(f"CREATE TABLE {table} (id bigint, n bigint)").fetchall()
            cursor.execute(f"INSERT INTO {table} VALUES (1, 1), (2, 1)").fetchall()
        try:
            # No working schema: a versioned table is never copied.
            dataset = Trino(connect=trino_connect).table(
                table.rsplit(".", 1)[-1],
                catalog=catalog,
                schema="quollara_tests",
                order_by=["id"],
            )
            with TrinoRuntime().bind(dataset) as execution:
                assert execution.source.consistency is qa.Consistency.TABLE_VERSION
                with trino_connect() as writer:
                    writer.cursor().execute(
                        f"INSERT INTO {table} VALUES (3, 1)"
                    ).fetchall()
                n = ir.col("n")
                result = execution.compute(
                    Plan(
                        {
                            "duplicates": ir.count_where(ir.is_duplicated(n)),
                            "first": ir.row_count(),
                        },
                        failing_rows={"rows": n.eq(1)},
                        scopes={"first": ir.col("id").eq(1)},
                    )
                )
                assert result.row_count == 2
                assert result.values == {"duplicates": 2, "first": 1}
                assert result.failing_rows is not None
                rows = result.failing_rows.materialize().rows
                assert rows["id"].to_pylist() == [1, 2]
        finally:
            with trino_connect() as connection:
                connection.cursor().execute(f"DROP TABLE IF EXISTS {table}").fetchall()

    @pytest.mark.parametrize("limit", [None, 0, 1, 10])
    def test_evidence_limits_keep_equal_rows_and_shared_membership(
        self, trino_connect: Callable[[], Any], limit: int | None
    ) -> None:
        with native_table(trino_connect, "n bigint", [(1,), (1,), (None,)]) as dataset:
            failures = qa.FailingRows(limit=limit)
            result = qa.run(
                qa.Suite(
                    "s",
                    dataset=dataset,
                    checks=[qa.rules.Unique("n"), qa.rules.Between("n", low=2)],
                ),
                runtime=TrinoRuntime(),
                failing_rows=failures,
            )
            assert result.error is None
            assert all(check.status == qa.Status.FAILED for check in result.checks)
            expected = 2 if limit is None else min(limit, 2)
            assert failures.all().num_rows == expected
            for check in result.checks:
                assert check.failing == 2
                assert failures.for_check(check).num_rows == expected
                assert (
                    failures.for_check(check.check_id)["n"].to_pylist()
                    == [1] * expected
                )

    def test_scoped_duplicates_and_arithmetic_failures_are_independent(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        with (
            native_table(
                trino_connect,
                "id bigint, n bigint, active boolean",
                [(1, 1, True), (2, 1, False), (3, 2**63 - 1, False)],
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            c = ir.col
            plan = Plan(
                {
                    "scoped": ir.count_where(ir.is_duplicated(c("n"))),
                    "overflow": ir.maximum(c("n") + 1),
                    "rows": ir.row_count(),
                    "bad_scope": ir.row_count(),
                },
                failing_rows={"hidden": ((c("n") + 1).gt(0)) & ir.lit(False)},
                failing_rows_limit=0,
                scopes={"scoped": c("active"), "bad_scope": (c("n") + 1).gt(0)},
            )
            result = execution.compute(plan)
            # The row the scope fails on is left out of the key it scopes.
            assert result.values == {"scoped": 0, "rows": 3, "bad_scope": 2}
            assert set(result.errors) == {"overflow", "hidden"}

    def test_list_short_circuit_cannot_hide_later_arithmetic_errors(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        with (
            native_table(
                trino_connect, "a array(bigint)", [([1, 2**63 - 1],)]
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            result = execution.compute(
                Plan(
                    {
                        "bad": ir.count_where(
                            ir.col("a").list_any(lambda x: (x + 1).gt(0))
                        ),
                        "rows": ir.row_count(),
                    }
                )
            )
            assert result.values == {"rows": 1}
            assert str(result.errors["bad"]) == "add result does not fit signed Int64"

    def test_a_query_trino_rejects_is_its_checks_error_with_trinos_code(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        with native_table(trino_connect, "email varchar", [("a@x.org",)]) as dataset:
            # Over Joni's limit on repeats: Trino rejects the pattern's query.
            checks = [qa.rules.Matches("email", "a{100001}"), qa.rules.NotNull("email")]
            suite = qa.Suite("emails", dataset=dataset, checks=checks)
            result = qa.run(suite, runtime=TrinoRuntime())

        rejected, other = result.checks
        assert other.status is qa.Status.PASSED
        error = rejected.error
        assert error is not None
        assert (error.step, error.type, error.raised_by, error.cause) == (
            qa.Step.COMPUTE,
            qa.ErrorType.UNKNOWN,
            "TrinoTable",
            "trino.exceptions.TrinoUserError",
        )
        assert error.engine_code == "INVALID_FUNCTION_ARGUMENT"
        assert error.message == (
            "Could not compute the check: Trino reported INVALID_FUNCTION_ARGUMENT. "
            "The full error is in the 'quollara' log."
        )
        assert set(error.details) == {"query_id"}

    def test_json_and_a_column_quollara_cannot_read(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        rows = [
            (i, payload, f"00000000-0000-0000-0000-00000000000{i}")
            for i, payload in enumerate(PAYLOADS, start=1)
        ]
        with native_table(
            trino_connect,
            "id bigint, payload json, shape uuid",
            rows,
            order_by=["id"],
            values=["?", "json_parse(?)", "CAST(? AS uuid)"],
        ) as table:
            check_json(table, TrinoRuntime())
            check_unreadable(table, TrinoRuntime(), "uuid")

    def test_unsupported_columns_leave_other_checks_running(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        with (
            native_table(
                trino_connect,
                "n bigint, precise timestamp(9), payload row(good bigint, bad uuid)",
                [(1, None, (2, None))],
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            plan = Plan(
                {
                    "rows": ir.row_count(),
                    "precise": ir.minimum(ir.col("precise")),
                    "nested": ir.minimum(ir.col("payload").field("good")),
                    "bad": ir.count(ir.col("payload").field("bad")),
                }
            )
            checked = typecheck.check_plan(plan, execution.schema)
            result = checked.completed(execution.compute(checked.plan))
            assert result.values == {"rows": 1, "nested": 2}
            assert set(result.errors) == {"precise", "bad"}

    def test_views_are_materialized_once_and_capture_nested_values(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        with native_table(
            trino_connect,
            'id bigint, payload row("a.b" array(bigint))',
            [(1, ([1, None],)), (2, None)],
            order_by=["id"],
        ) as dataset:
            name = dataset.path[-1] + "_view"
            with trino_connect() as connection:
                cursor = connection.cursor()
                cursor.execute(
                    f"CREATE VIEW memory.quollara_tests.{name} AS "
                    f"SELECT * FROM memory.quollara_tests.{dataset.path[-1]}"
                ).fetchall()
                try:
                    view = replace(dataset, path=(*dataset.path[:-1], name))
                    with TrinoRuntime().bind(view) as execution:
                        result = execution.compute(
                            Plan({}, failing_rows={"all": ir.lit(True)})
                        )
                        assert result.failing_rows is not None
                        assert result.failing_rows.materialize().rows.to_pylist() == [
                            {"id": 1, "payload": {"a.b": [1, None]}},
                            {"id": 2, "payload": None},
                        ]
                finally:
                    cursor.execute(f"DROP VIEW memory.quollara_tests.{name}").fetchall()
                    cursor.close()

    def test_rejected_query_does_not_destroy_the_working_copy(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        with (
            native_table(trino_connect, "n bigint", [(1,)]) as dataset,
            dataset.open_sql() as relation,
        ):
            with pytest.raises(SqlQueryError):
                relation.query(SqlQuery("SELECT nonexistent"))
            assert relation.query(
                SqlQuery("SELECT count(*) AS n FROM " + relation.source.text)
            ) == [{"n": 1}]

    def test_quoted_names_and_parameter_values_remain_literal(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        value = "'; DROP TABLE anything; --"
        with (
            native_table(
                trino_connect, '"a""b:p0" varchar, "_SQL_VALUE" bigint', [(value, 1)]
            ) as dataset,
            TrinoRuntime().bind(dataset) as execution,
        ):
            result = execution.compute(
                Plan(
                    {"match": ir.count_where(ir.col('a"b:p0').eq(value))},
                    failing_rows={"rows": ir.col('a"b:p0').eq(value)},
                )
            )
            assert result.values == {"match": 1}
            assert result.failing_rows is not None
            assert result.failing_rows.materialize().rows['a"b:p0'].to_pylist() == [
                value
            ]

    def test_a_suite_where_copies_only_the_rows_it_selects(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        today, yesterday = date(2026, 10, 27), date(2026, 10, 26)
        rows = [(1, yesterday), (2, today), (None, today), (3, yesterday)]
        with native_table(trino_connect, "id bigint, day date", rows) as dataset:
            with TrinoRuntime().bind(dataset, ir.col("day").eq(today)) as execution:
                held = execution.source.details["working_table"].split(".")
                copy = ".".join(f'"{part}"' for part in held)
                with trino_connect() as reader:
                    cursor = reader.cursor()
                    copied = cursor.execute(f"SELECT count(*) FROM {copy}").fetchall()
                result = execution.compute(Plan({"ids": ir.count(ir.col("id"))}))
            assert copied == [[2]]
            assert (result.row_count, result.values) == (2, {"ids": 1})

            suite = qa.Suite(
                "events",
                dataset=dataset,
                where=ir.col("day").eq(today),
                checks=[qa.rules.NotNull("id")],
            )
            run = qa.run(suite, runtime=TrinoRuntime())
            assert (run.row_count, run.where) == (2, "day is 2026-10-27")
            assert run.checks[0].failing == 1

    @pytest.mark.parametrize(
        "setting", ["QUOLLARA_TRINO_ICEBERG_CATALOG", "QUOLLARA_TRINO_DELTA_CATALOG"]
    )
    def test_a_suite_where_reads_a_pinned_version_through_its_condition(
        self, trino_connect: Callable[[], Any], setting: str
    ) -> None:
        catalog = os.environ.get(setting)
        if not catalog:
            pytest.skip(f"set {setting} for pinned-version tests")
        table = f"{catalog}.quollara_tests.test_{uuid.uuid4().hex}"
        with trino_connect() as connection:
            cursor = connection.cursor()
            cursor.execute(
                f"CREATE SCHEMA IF NOT EXISTS {catalog}.quollara_tests"
            ).fetchall()
            cursor.execute(f"CREATE TABLE {table} (id bigint, day date)").fetchall()
            cursor.execute(
                f"INSERT INTO {table} VALUES (1, DATE '2026-10-26'), "
                "(2, DATE '2026-10-27'), (3, DATE '2026-10-27')"
            ).fetchall()
        try:
            dataset = Trino(connect=trino_connect).table(
                table.rsplit(".", 1)[-1], catalog=catalog, schema="quollara_tests"
            )
            today = ir.col("day").eq(date(2026, 10, 27))
            with TrinoRuntime().bind(dataset, today) as execution:
                with trino_connect() as writer:
                    writer.cursor().execute(
                        f"INSERT INTO {table} VALUES (4, DATE '2026-10-27')"
                    ).fetchall()
                result = execution.compute(Plan({"ids": ir.count(ir.col("id"))}))
            assert "working_table" not in execution.source.details
            assert (result.row_count, result.values) == (2, {"ids": 2})
        finally:
            with trino_connect() as connection:
                connection.cursor().execute(f"DROP TABLE IF EXISTS {table}").fetchall()

    def test_the_record_names_each_query_trino_ran_for_the_run(
        self, trino_connect: Callable[[], Any]
    ) -> None:
        with native_table(
            trino_connect, "id bigint, n bigint", [(1, 1), (2, 250)], order_by=["id"]
        ) as dataset:
            suite = qa.Suite(
                "links", dataset=dataset, checks=[qa.rules.Between("n", 1, 100)]
            )
            result = qa.run(
                suite,
                runtime=TrinoRuntime(),
                failing_rows=qa.FailingRows(),
                labels={"pipeline": "daily"},
            )

        assert result.status is qa.Status.FAILED
        assert result.labels == {"pipeline": "daily"}
        assert table_columns(result) == [("id", "int64"), ("n", "int64")]
        jobs = result.engine_jobs
        ids = ", ".join(f"'{job.job_id}'" for job in jobs)
        with trino_connect() as reader:
            cursor = reader.cursor()
            cursor.execute(
                "SELECT query_id, query FROM system.runtime.queries "
                f"WHERE query_id IN ({ids})"
            )
            ran = dict(cursor.fetchall())
        # Every ID is one of Trino's queries, each recorded once.
        assert len(ran) == len(jobs)
        steps = {job.step for job in jobs}
        assert steps == {
            qa.Step.READ,
            qa.Step.COMPUTE,
            qa.Step.LOAD_FAILING_ROWS,
            qa.Step.CLEAN_UP,
        }
        read = [ran[job.job_id] for job in jobs if job.step is qa.Step.READ]
        assert any(text.startswith("CREATE TABLE") for text in read)
        assert jobs[-1].step is qa.Step.CLEAN_UP
        assert ran[jobs[-1].job_id].startswith("DROP TABLE")
