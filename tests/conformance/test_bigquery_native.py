"""Compare native BigQuery evaluation with the independent IR definition.

Fixtures are seeded outside the SDK. Local Arrow storage types that have no
native BigQuery equivalent are covered by explicit capability tests instead.
"""

from __future__ import annotations

import pytest
from support.bigquery import native_table as native_table
from support.native import ROWS, expressions

from quollara.core import ir, reference, typecheck
from quollara.core.runtime import Plan
from quollara.runtimes.bigquery import BigQueryRuntime
from quollara.sources.bigquery import BigQueryTable

from .values import same, within_mean_accuracy

pytestmark = [pytest.mark.integration, pytest.mark.bigquery]


class TestBigQueryNativeExpressions:
    def test_native_values_and_scopes_match_the_reference(
        self, native_table: BigQueryTable
    ) -> None:
        nodes: list[ir.Agg] = [
            ir.count_where(expression) for expression in expressions()
        ]
        for column in (
            "f",
            "g",
            "n",
            "amount",
            "sku",
            "active",
            "created",
            "ts",
            "local",
            "clock",
        ):
            for aggregate in (ir.count, ir.n_unique, ir.minimum, ir.maximum):
                nodes.append(aggregate(ir.col(column)))
        nodes.extend(ir.mean(ir.col(column)) for column in ("n", "g", "amount"))
        with BigQueryRuntime().bind(native_table) as execution:
            for scope in (None, ir.col("status").eq("paid")):
                selected = (
                    ROWS
                    if scope is None
                    else [row for row in ROWS if row["status"] == "paid"]
                )
                for start in range(0, len(nodes), 16):
                    metrics = {
                        str(i): node for i, node in enumerate(nodes[start : start + 16])
                    }
                    plan = Plan(
                        metrics,
                        scopes={} if scope is None else dict.fromkeys(metrics, scope),
                    )
                    checked = typecheck.check_plan(plan, execution.schema)
                    result = checked.completed(execution.compute(checked.plan))
                    assert result.errors == {}, result.errors
                    for key, node in metrics.items():
                        resolved = typecheck.resolve(node, execution.schema)
                        if isinstance(resolved, ir.Mean):
                            inputs = [
                                reference.evaluate(resolved.operand, selected, i)
                                for i in range(len(selected))
                            ]
                            assert within_mean_accuracy(result.values[key], inputs), (
                                str(node)
                            )
                        else:
                            assert same(
                                result.values[key],
                                reference.aggregate(resolved, selected),
                            ), str(node)
