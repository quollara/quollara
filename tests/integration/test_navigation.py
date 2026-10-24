"""Run the same recursive paths in BigQuery, Polars and the reference."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pytest
from support.bigquery import native_table as native_table
from support.bigquery import nested_table as nested_table
from support.runtime import compute

import quollara as qa
from quollara.core import ir, reference, typecheck
from quollara.core.runtime import Plan
from quollara.core.sql import SqlQuery
from quollara.runtimes.bigquery import BigQueryRuntime
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources.bigquery import BigQueryTable

pytestmark = [pytest.mark.integration, pytest.mark.bigquery]


class TestNavigation:
    def test_mixed_paths_and_fifteen_field_levels_keep_exact_semantics(
        self, nested_table: BigQueryTable
    ) -> None:
        payload = ir.col("payload")
        customer = payload.field("customer")
        amount = customer.field("amount")
        groups = payload.field("groups")
        entries = groups.list_get(0).field("entries")
        quantity = entries.list_get(0).field("quantity")
        deep: ir.Expr = ir.col("deep")
        for _ in range(14):
            deep = deep.field("child")
        plan = Plan(
            {
                "rows": ir.row_count(),
                "emails": ir.count(customer.field("email")),
                "amounts": ir.count(amount),
                "maximum_amount": ir.maximum(amount),
                "added": ir.count_where((amount + amount).eq(Decimal("2.20"))),
                "groups": ir.count(groups.list_len()),
                "empty_groups": ir.count_where(groups.list_len().eq(0)),
                "positive_first": ir.count_where(quantity.gt(0)),
                "positive_last": ir.count_where(
                    entries.list_get(-1).field("quantity").gt(2)
                ),
                "out_of_range": ir.count(entries.list_get(2**63 - 1)),
                "negative_out_of_range": ir.count(entries.list_get(-(2**63))),
                "deep": ir.count_where(deep.eq(7)),
                "scope": ir.count_where(quantity.gt(0)),
                "bad": ir.count(customer.field("missing")),
            },
            scopes={"scope": ir.col("id").lt(4)},
        )
        expected = {
            "rows": 5,
            "emails": 2,
            "amounts": 2,
            "maximum_amount": Decimal("2.20"),
            "added": 1,
            "groups": 4,
            "empty_groups": 1,
            "positive_first": 1,
            "positive_last": 1,
            "out_of_range": 0,
            "negative_out_of_range": 0,
            "deep": 4,
            "scope": 0,
        }
        with BigQueryRuntime().bind(nested_table) as execution:
            assert typecheck.access_field(
                amount, execution.schema
            ).type == pa.decimal128(10, 2)
            checked = typecheck.check_plan(plan, execution.schema)
            result = checked.completed(execution.compute(checked.plan))
            assert set(result.errors) == {"bad"}, result.errors
            assert "field 'missing' not found" in result.errors["bad"]
            assert result.values == expected
            # A test-only download provides the identical native values and
            # declared schema to the other implementations; SDK runs stay remote.
            with nested_table.open_sql() as relation:
                raw = relation.fetch(
                    SqlQuery(
                        f"SELECT * EXCEPT(`{relation.row_id}`) "
                        f"FROM `{'.'.join(relation.table)}` ORDER BY id"
                    )
                )
                table = raw.cast(execution.schema, safe=True)
            local = compute(PolarsRuntime(), table, plan)
            assert local.values == expected
            assert set(local.errors) == {"bad"}
            for key, node in checked.plan.metrics.items():
                rows = table.to_pylist()
                if key in checked.plan.scopes:
                    rows = [row for row in rows if row["id"] < 4]
                assert reference.aggregate(node, rows) == expected[key]

    @pytest.mark.parametrize("limit", [None, 1, 0])
    def test_nested_conditions_export_parent_rows_and_preserve_nested_decimals(
        self, nested_table: BigQueryTable, tmp_path: Path, limit: int | None
    ) -> None:
        payload = ir.col("payload")
        quantity = (
            payload.field("groups")
            .list_get(0)
            .field("entries")
            .list_get(0)
            .field("quantity")
        )
        suite = qa.Suite(
            "nested",
            dataset=nested_table,
            checks=[
                qa.rules.Satisfies(quantity.gt(0), name="positive"),
                qa.rules.Satisfies(quantity.ge(3), name="large"),
            ],
        )
        destination = qa.export.ParquetDataset(tmp_path, limit=limit)
        result = qa.run(suite, runtime=BigQueryRuntime(), failing_rows=destination)
        assert result.read_error is None, result.read_error
        assert result.runtime_error is None, result.runtime_error
        assert result.failing_rows is not None
        assert result.failing_rows.saved, result.failing_rows.error
        assert [check.failing_count for check in result.checks] == [1, 2]
        assert [check.skipped for check in result.checks] == [3, 3]
        assert result.checks[0].missing_columns == (str(quantity),)
        rows = destination.all()
        assert rows.column("id").to_pylist() == (
            [4, 5] if limit is None else [4, 5] if limit == 1 else []
        )
        assert typecheck.access_field(
            payload.field("customer").field("amount"), rows.schema
        ).type == pa.decimal128(10, 2)
