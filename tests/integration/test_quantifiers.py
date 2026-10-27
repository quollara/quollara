"""List predicates execute remotely and export original parent rows."""

from pathlib import Path

import pytest
from support.bigquery import native_table as native_table
from support.bigquery import nested_table as nested_table

import quollara as qa
from quollara.core import ir, typecheck
from quollara.core.runtime import Plan
from quollara.runtimes.bigquery import BigQueryRuntime
from quollara.sources.bigquery import BigQueryTable

pytestmark = [pytest.mark.integration, pytest.mark.bigquery]


class TestListPredicates:
    def test_nested_correlated_checked_and_window_expressions(
        self, nested_table: BigQueryTable
    ) -> None:
        groups = ir.col("payload").field("groups")
        positive = groups.list_all(
            lambda group: group.field("entries").list_all(
                lambda item: item.field("quantity").gt(0)
            )
        )
        any_positive = groups.list_any(
            lambda group: group.field("entries").list_any(
                lambda item: item.field("quantity").gt(0)
            )
        )
        correlated = groups.list_any(
            lambda group: group.field("entries").list_any(
                lambda item: item.field("quantity").gt(ir.col("id") + ir.col("id"))
            )
        )
        outer = groups.list_any(
            lambda group: group.field("entries").list_any(
                lambda item: item.field("quantity").gt(
                    group.field("entries").list_len()
                )
            )
        )
        plan = Plan(
            {
                "all": ir.count_where(positive),
                "any": ir.count_where(any_positive),
                "false": ir.count_where(~positive),
                "null": ir.count_where(positive.is_null()),
                "correlated": ir.count_where(correlated),
                "outer": ir.count_where(outer),
                "scope": ir.count_where(positive),
                "window": ir.count_where(ir.is_duplicated(positive)),
                "bad_element": ir.count_where(
                    groups.list_any(
                        lambda group: group.field("entries").list_any(
                            lambda item: (
                                item.field("quantity") + ir.lit(2**63 - 3)
                            ).gt(0)
                        )
                    )
                ),
                "bad": ir.count_where(
                    groups.list_any(lambda _: (ir.lit(2**63 - 1) + ir.lit(1)).gt(0))
                ),
            },
            scopes={"scope": ir.col("id").lt(4)},
        )
        with BigQueryRuntime().bind(nested_table) as execution:
            checked = typecheck.check_plan(plan, execution.schema)
            assert checked.errors == {}
            result = execution.compute(checked.plan)
            assert set(result.errors) == {"bad", "bad_element"}, result.errors
            assert result.values == {
                "all": 3,
                "any": 1,
                "false": 1,
                "null": 1,
                "correlated": 0,
                "outer": 1,
                "scope": 2,
                "window": 3,
            }

    @pytest.mark.parametrize("limit", [None, 1, 0])
    def test_exports_failing_parents_with_membership_and_limits(
        self, nested_table: BigQueryTable, tmp_path: Path, limit: int | None
    ) -> None:
        groups = ir.col("payload").field("groups")
        positive = groups.list_all(
            lambda group: group.field("entries").list_all(
                lambda item: item.field("quantity").gt(0)
            )
        )
        any_positive = groups.list_any(
            lambda group: group.field("entries").list_any(
                lambda item: item.field("quantity").gt(0)
            )
        )
        destination = qa.export.ParquetDataset(tmp_path, limit=limit)
        result = qa.run(
            qa.Suite(
                "arrays",
                dataset=nested_table,
                checks=[
                    qa.rules.Satisfies(positive, name="all"),
                    qa.rules.Satisfies(any_positive, name="any"),
                ],
            ),
            runtime=BigQueryRuntime(),
            failing_rows=destination,
        )
        assert result.read_error is None, result.read_error
        assert result.runtime_error is None, result.runtime_error
        assert result.failing_rows is not None
        assert result.failing_rows.saved, result.failing_rows.error
        assert [check.failing_count for check in result.checks] == [1, 3]
        assert [check.skipped for check in result.checks] == [1, 1]
        assert result.checks[0].missing_columns == (str(positive),)
        assert destination.all().column("id").to_pylist() == (
            [2, 3, 5] if limit is None else [2, 5] if limit == 1 else []
        )

    @pytest.mark.parametrize("depth", [1, 4, 12])
    def test_recursive_bindings_execute_with_linear_query_size(
        self, native_table: BigQueryTable, depth: int
    ) -> None:
        import pyarrow as pa
        from google.cloud import bigquery

        from quollara.core.sql import SqlQuery
        from quollara.runtimes._sql.compiler import SqlCompiler
        from quollara.runtimes.bigquery._dialect import BigQueryDialect
        from quollara.sources.bigquery._client import _parameter

        dtype: pa.DataType = pa.int64()
        value = "1"
        for _ in range(depth):
            dtype = pa.list_(pa.struct([("values", dtype)]))
            value = f"[STRUCT({value} AS values)]"

        def predicate(operand: ir.Expr, remaining: int) -> ir.Expr:
            if not remaining:
                return (operand + ir.lit(2**63 - 1)).gt(0)
            return operand.list_all(
                lambda item: predicate(item.field("values"), remaining - 1)
            )

        schema = pa.schema([("x", dtype)])
        expression = predicate(ir.col("x"), depth)
        typecheck.check_predicate(expression, schema)
        query = SqlCompiler(
            BigQueryDialect(), schema, SqlQuery("`inline`"), ("_id",)
        ).metric(ir.count_where(expression))
        sql = query.text.replace("FROM `inline`", f"FROM (SELECT {value} AS x)")
        assert len(sql) < 4000 * depth
        config = bigquery.QueryJobConfig(
            maximum_bytes_billed=50 * 1024**2,
            query_parameters=[_parameter(parameter) for parameter in query.parameters],
        )
        job = native_table.source.client.query(sql, job_config=config)
        row = next(iter(job.result(timeout=60)))
        assert row["value"] == 0
        assert row["errors"] == 1
