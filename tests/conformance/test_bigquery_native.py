"""Compare native BigQuery evaluation with the independent IR definition.

Fixtures are seeded outside the SDK. Local Arrow storage types that have no
native BigQuery equivalent are covered by explicit capability tests instead.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

import pytest
from support.bigquery import native_table as native_table

from quollara.core import ir, reference, typecheck
from quollara.core.runtime import Plan
from quollara.runtimes.bigquery import BigQueryRuntime
from quollara.sources.bigquery import BigQueryTable

from .values import same, within_mean_accuracy

pytestmark = [pytest.mark.integration, pytest.mark.bigquery]

ROWS: list[dict[str, Any]] = [
    {
        "sku": "A",
        "status": "paid",
        "active": False,
        "n": 2**63 - 1,
        "other": 1,
        "f": math.nan,
        "g": 1e308,
        "amount": Decimal("1.10"),
        "dates": "2024-02-29",
        "created": date(2024, 2, 29),
        "ts": datetime(2024, 2, 29, 12, tzinfo=UTC),
        "local": datetime(2024, 2, 29, 12),
        "clock": time(12),
    },
    {
        "sku": "A",
        "status": "new",
        "active": False,
        "n": 0,
        "other": 1,
        "f": math.nan,
        "g": 1e308,
        "amount": Decimal("1.10"),
        "dates": "2023-02-29",
        "created": None,
        "ts": None,
        "local": None,
        "clock": None,
    },
    {
        "sku": "B",
        "status": "paid",
        "active": True,
        "n": -1,
        "other": 1,
        "f": -math.inf,
        "g": -1e308,
        "amount": None,
        "dates": "2024-2-29",
        "created": None,
        "ts": None,
        "local": None,
        "clock": None,
    },
    {
        "sku": "B",
        "status": "paid",
        "active": None,
        "n": 1,
        "other": 1,
        "f": None,
        "g": 0.0,
        "amount": Decimal("2.20"),
        "dates": None,
        "created": None,
        "ts": None,
        "local": None,
        "clock": None,
    },
]


def expressions() -> list[ir.Expr]:
    c = ir.col
    values: list[ir.Expr] = [
        ir.lit(True),
        ir.lit(False),
        ~c("active"),
        c("active") & ~c("active"),
        c("active") | ~c("active"),
        c("active").is_null(),
        c("f").near(c("f"), within=0),
        c("g").near(1e308, within=1),
        c("f").is_in([]),
        c("f").is_in([-math.inf, 0.0]),
        c("sku").is_in(["A", "x"]),
        c("sku").between("A", "B"),
        c("f").between(-math.inf, math.inf),
        c("sku").matches("^[AB]$"),
        c("dates").is_valid_date(),
        c("sku").str_len().eq(1),
        ir.is_duplicated(c("f")),
        ir.is_duplicated(c("sku"), c("active")),
        ir.is_duplicated(ir.is_duplicated(c("sku"))),
        ir.is_duplicated(ir.lit(7)),
        ir.count_true(c("active"), c("f").is_null()).eq(1),
        ir.count_true().eq(0),
        (c("amount") + c("amount")).ge(Decimal("2.20")),
        (c("g") + c("g")).eq(math.inf),
        c("created").eq(date(2024, 2, 29)),
        c("ts").eq(datetime(2024, 2, 29, 12, tzinfo=UTC)),
        c("local").eq(datetime(2024, 2, 29, 12)),
        c("clock").eq(time(12)),
    ]
    for op in ir.CompareOp:
        for column, literal in (
            ("f", 0.0),
            ("n", 0),
            ("amount", Decimal("1.10")),
            ("active", True),
            ("sku", "A"),
        ):
            values.append(ir.Compare(op, c(column), ir.lit(literal)))
        values.append(ir.Compare(op, c("f"), c("f")))
    return values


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
