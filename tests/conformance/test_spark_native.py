"""Native Spark expressions checked against the independent IR definition."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, cast

import pyarrow as pa
import pytest
from hypothesis import given
from pyspark.sql import SparkSession
from pyspark.sql import functions as sf
from support.native import ROWS, expressions
from support.spark import spark_session as spark_session

from quollara.core import ir, reference, typecheck
from quollara.core.runtime import Execution, Plan
from quollara.runtimes.spark import SparkRuntime
from quollara.sources import SparkDataFrame

from .means import EXTREME_MEANS
from .strategies import mean_tables
from .values import same, within_mean_accuracy

pytestmark = pytest.mark.spark


def _assert_metrics(
    execution: Execution,
    nodes: Sequence[ir.Agg],
    rows: list[dict[str, Any]],
    scope: ir.Expr | None = None,
) -> None:
    for start in range(0, len(nodes), 12):
        metrics = {str(i): n for i, n in enumerate(nodes[start : start + 12])}
        plan = Plan(
            metrics, scopes={} if scope is None else dict.fromkeys(metrics, scope)
        )
        checked = typecheck.check_plan(plan, execution.schema)
        result = checked.completed(execution.compute(checked.plan))
        assert result.errors == {}, result.errors
        for key, node in metrics.items():
            resolved = typecheck.resolve(node, execution.schema)
            if isinstance(resolved, ir.Mean):
                inputs = [
                    reference.evaluate(resolved.operand, rows, i)
                    for i in range(len(rows))
                ]
                assert within_mean_accuracy(result.values[key], inputs), str(node)
            else:
                assert same(result.values[key], reference.aggregate(resolved, rows)), (
                    str(node),
                    result.values[key],
                )


class TestSparkNativeExpressions:
    def test_values_and_scopes_match_the_reference(
        self, spark_session: SparkSession
    ) -> None:
        rows: list[dict[str, Any]] = [
            {k: v for k, v in row.items() if k != "clock"} for row in ROWS
        ]
        frame = spark_session.createDataFrame(pa.Table.from_pylist(rows)).withColumn(
            "local", sf.col("local").cast("timestamp_ntz")
        )
        nodes: list[ir.Agg] = [
            ir.count_where(e)
            for e in expressions()
            if "clock" not in ir.referenced_columns(e)
        ]
        for column in rows[0]:
            for agg in (ir.count, ir.n_unique, ir.minimum, ir.maximum):
                nodes.append(agg(ir.col(column)))
        nodes.extend(ir.mean(ir.col(column)) for column in ("n", "f", "g", "amount"))
        with SparkRuntime().bind(SparkDataFrame(frame)) as execution:
            _assert_metrics(execution, nodes, rows)
            scope = ir.col("status").eq("paid")
            _assert_metrics(
                execution, nodes, [r for r in rows if r["status"] == "paid"], scope
            )

    @pytest.mark.parametrize("empty", [False, True])
    def test_nested_navigation_and_kleene_logic(
        self, spark_session: SparkSession, empty: bool
    ) -> None:
        rows: list[dict[str, Any]] = [
            {"n": 2, "a": [1, None, 3], "b": [[1], [], None], "s": {"x.y": "😀é"}},
            {"n": None, "a": [], "b": [], "s": None},
            {"n": 0, "a": None, "b": None, "s": {"x.y": None}},
            {"n": -1, "a": [-1, 0], "b": [[1, None], [2]], "s": {"x.y": ""}},
        ]
        schema = "n long, a array<long>, b array<array<long>>, s struct<`x.y`:string>"
        frame = spark_session.createDataFrame(
            [] if empty else [tuple(row.values()) for row in rows], schema
        )
        c = ir.col
        exprs = [
            c("a").list_len().eq(0),
            c("s").field("x.y").str_len().eq(3),
            c("a").list_all(lambda e: e.gt(0)),
            c("a").list_any(lambda e: e.gt(0)),
            c("a").list_any(lambda e: e.eq(c("n"))),
            c("b").list_all(
                lambda outer: outer.list_any(lambda inner: inner.gt(c("n")))
            ),
            c("b").list_any(
                lambda outer: outer.list_all(lambda inner: inner.eq(outer.list_len()))
            ),
        ]
        exprs.extend(
            c("a").list_get(i).is_null() for i in (-(2**62), -3, -1, 0, 3, 2**62)
        )
        nodes: list[ir.Agg] = [
            ir.row_count(),
            ir.mean(c("n")),
            ir.minimum(c("n")),
            ir.maximum(c("n")),
        ]
        nodes.extend(ir.count_where(e) for e in exprs)
        with SparkRuntime().bind(SparkDataFrame(frame)) as execution:
            _assert_metrics(execution, nodes, [] if empty else rows)

    def test_float32_comparisons_widen_before_comparing(
        self, spark_session: SparkSession
    ) -> None:
        table = pa.table(
            {"f": pa.array([0.1, None, math.nan, math.inf, -math.inf], pa.float32())}
        )
        c = ir.col("f")
        nodes: list[ir.Agg] = [
            ir.count_where(e)
            for e in [
                c.eq(0.1),
                c.ne(0.1),
                c.is_in([0.1]),
                c.near(0.1, within=0),
                c.between(0.1, 0.1),
            ]
        ]
        with SparkRuntime().bind(
            SparkDataFrame(spark_session.createDataFrame(table))
        ) as execution:
            _assert_metrics(execution, nodes, table.to_pylist())

    def test_regexes_and_calendar_dates_have_portable_semantics(
        self, spark_session: SparkSession
    ) -> None:
        strings = [
            None,
            "",
            "A",
            "A\n",
            "A\r",
            "A\r\n",
            "é",
            "😀",
            "a\v",
            "$",
            "]",
            "2024-02-29",
            "2023-02-29",
            "0000-01-01",
            "0001-01-01",
            "9999-12-31",
            "2024-1-01",
            "2024-01-01\n",
        ]
        patterns = [
            r"^A$",
            r"(?m)^A$",
            r"(?m)^(?-m:A$)",
            r"(?m:A$)|^$",
            r"(?m)^$",
            r"(?s:.)",
            r"(?s)^A.$",
            r"^.$",
            r"\U0001f600",
            r"(?P<group_name>A)",
            r"\v",
            r"[$]",
            r"[]]",
            r"\$",
        ]
        rows: list[dict[str, Any]] = [{"s": s} for s in strings]
        frame = spark_session.createDataFrame([(row["s"],) for row in rows], "s string")
        nodes: list[ir.Agg] = [ir.count_where(ir.col("s").matches(p)) for p in patterns]
        nodes += [
            ir.count_where(ir.col("s").is_valid_date()),
            ir.maximum(ir.col("s").str_len()),
        ]
        with SparkRuntime().bind(SparkDataFrame(frame)) as execution:
            _assert_metrics(execution, nodes, rows)

    def test_extreme_finite_and_special_means(
        self, spark_session: SparkSession
    ) -> None:
        # Independent numerical contract; combine cases as columns in one batch.
        cases = [cast(list[float | None], p.values[0]) for p in EXTREME_MEANS]
        length = max(map(len, cases))
        table = pa.table(
            {
                str(i): pa.array([*v, *([None] * (length - len(v)))], pa.float64())
                for i, v in enumerate(cases)
            }
        )
        nodes: list[ir.Agg] = [ir.mean(ir.col(name)) for name in table.column_names]
        with SparkRuntime().bind(
            SparkDataFrame(spark_session.createDataFrame(table))
        ) as execution:
            _assert_metrics(execution, nodes, table.to_pylist())


class TestSparkGeneratedMeans:
    @given(table=mean_tables())
    def test_accuracy_across_native_numeric_storage_ranges(
        self, spark_session: SparkSession, table: pa.Table
    ) -> None:
        frame = spark_session.createDataFrame(table)
        with SparkRuntime().bind(SparkDataFrame(frame)) as execution:
            _assert_metrics(execution, [ir.mean(ir.col("x"))], table.to_pylist())
