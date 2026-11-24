from typing import Any

import pyarrow as pa
import pytest
from pyspark.sql import SparkSession
from support.errors import typed
from support.spark import spark_session as spark_session

import quollara as qa
from quollara.core import ir, typecheck
from quollara.core.errors import ErrorType, ExecutionError, UnsupportedDatasetError
from quollara.core.runtime import ComputeResult, Plan
from quollara.runtimes.spark import SparkRuntime
from quollara.sources import InMemory, SparkDataFrame


def _measured(execution: Any, plan: Plan) -> ComputeResult:
    checked = typecheck.check_plan(plan, execution.schema)
    return checked.completed(execution.compute(checked.plan))


class TestSparkRuntime:
    def test_rejects_other_sources_before_reading(self) -> None:
        with pytest.raises(UnsupportedDatasetError, match="native Spark"):
            SparkRuntime().bind(InMemory({"x": [1]}))
        assert SparkRuntime().name == "spark"

    def test_hundreds_of_checks_run_together(self, spark_session: SparkSession) -> None:
        # Each check's bound is its own literal, so no two checks share SQL.
        frame = spark_session.createDataFrame(
            pa.table({f"n{k}": list(range(12)) for k in range(10)})
        )
        checks = [
            qa.rules.Between(f"n{k}", low=0, high=high, name=f"n{k} to {high}")
            for k in range(10)
            for high in range(30)
        ]
        suite = qa.Suite("wide", dataset=SparkDataFrame(frame), checks=checks)

        result = qa.run(suite, runtime=SparkRuntime())

        assert result.error is None
        assert [check.failing for check in result.checks] == [
            max(0, 11 - high) for _ in range(10) for high in range(30)
        ]

    def test_captures_equal_rows_once_per_identity_and_keeps_memberships(
        self, spark_session: SparkSession
    ) -> None:
        frame = spark_session.createDataFrame(
            pa.table({"id": [0, 1, 2, 3], "value": [2, 2, None, 4]})
        )
        c = ir.col
        source = SparkDataFrame(frame, order_by=["id"])
        with SparkRuntime().bind(source) as execution:
            result = _measured(
                execution,
                Plan(
                    {"count": ir.row_count()},
                    {
                        "a": c("value").eq(2),
                        "b": c("value").lt(3),
                        "none": c("value").eq(99),
                        "missing": c("value").is_null(),
                    },
                    failing_rows_limit=2,
                ),
            )
            assert result.errors == {}
            assert result.values == {"count": 4}
            pending = result.failing_rows
            assert pending is not None
            assert pending.counts == {"a": 2, "b": 2, "none": 0, "missing": 1}
            failing = pending.materialize()
            assert failing.rows.to_pylist() == [
                {"id": 0, "value": 2},
                {"id": 1, "value": 2},
                {"id": 2, "value": None},
            ]
            assert {k: v.to_pylist() for k, v in failing.indices.items()} == {
                "a": [0, 1],
                "b": [0, 1],
                "none": [],
                "missing": [2],
            }
            assert failing.rows.schema == execution.schema
        with pytest.raises(ExecutionError, match="released"):
            pending.materialize()

    def test_errors_are_independent_even_when_a_limit_hides_overflow(
        self, spark_session: SparkSession
    ) -> None:
        frame = spark_session.createDataFrame(
            [(0, 2**63 - 1), (1, 0), (2, None)], "id long, n long"
        )
        c = ir.col
        overflow = (c("n") + 1).gt(0)
        with SparkRuntime().bind(SparkDataFrame(frame)) as execution:
            result = _measured(
                execution,
                Plan(
                    {
                        "safe": ir.count(c("n")),
                        "bad": ir.count_where(overflow),
                        "scoped": ir.count_where(overflow),
                        "bad_scope": ir.row_count(),
                    },
                    {"zero_limit": overflow},
                    failing_rows_limit=0,
                    scopes={"scoped": c("id").gt(0), "bad_scope": overflow},
                ),
            )
            assert result.row_count == 3
            # The row the scope fails on is left out of the keys it scopes.
            assert result.values == {"safe": 2, "scoped": 1, "bad_scope": 1}
            fits = "add result does not fit signed Int64"
            assert typed(result.errors) == {
                "bad": (ErrorType.INVALID_DATA, fits),
                "zero_limit": (ErrorType.INVALID_DATA, fits),
            }
            assert result.failing_rows is not None
            assert result.failing_rows.counts == {}
            assert result.failing_rows.materialize().rows.num_rows == 0

    @pytest.mark.parametrize("limit", [None, 0, 1])
    def test_scoped_duplicates_see_only_selected_rows(
        self, spark_session: SparkSession, limit: int | None
    ) -> None:
        frame = spark_session.createDataFrame(
            [(0, "A", True), (1, "A", False), (2, "B", True), (3, "B", True)],
            "id long, key string, selected boolean",
        )
        duplicate = ir.is_duplicated(ir.col("key"))
        with SparkRuntime().bind(SparkDataFrame(frame, order_by=["id"])) as execution:
            result = _measured(
                execution,
                Plan(
                    {
                        "all": ir.count_where(duplicate),
                        "scoped": ir.count_where(duplicate),
                    },
                    {"rows": duplicate},
                    failing_rows_limit=limit,
                    scopes={"scoped": ir.col("selected"), "rows": ir.col("selected")},
                ),
            )
            assert result.errors == {}
            assert result.values == {"all": 4, "scoped": 2}
            assert result.failing_rows is not None
            failing = result.failing_rows.materialize()
            expected = [2, 3] if limit is None else [2, 3][:limit]
            assert failing.rows["id"].to_pylist() == expected

    def test_arithmetic_in_later_elements_cannot_hide_behind_short_circuit(
        self, spark_session: SparkSession
    ) -> None:
        frame = spark_session.createDataFrame(
            [([0, 2**63 - 1],), ([],), (None,)], "a array<long>"
        )
        c = ir.col("a")
        nodes = {
            "any": ir.count_where(c.list_any(lambda e: (e + 1).gt(0))),
            "all": ir.count_where(c.list_all(lambda e: (e + 1).lt(0))),
            "empty_scope": ir.count_where(c.list_any(lambda e: (e + 1).gt(0))),
            "length": ir.maximum(c.list_len()),
        }
        with SparkRuntime().bind(SparkDataFrame(frame)) as execution:
            result = _measured(
                execution, Plan(nodes, scopes={"empty_scope": c.list_len().eq(0)})
            )
            assert result.values == {"length": 2, "empty_scope": 0}
            assert set(result.errors) == {"any", "all"}

    def test_unsupported_native_column_does_not_block_other_checks(
        self, spark_session: SparkSession
    ) -> None:
        frame = spark_session.sql("SELECT 1 AS id, INTERVAL '1' MONTH AS interval")
        with SparkRuntime().bind(SparkDataFrame(frame)) as execution:
            result = _measured(
                execution,
                Plan(
                    {
                        "good": ir.maximum(ir.col("id")),
                        "unsupported": ir.count(ir.col("interval")),
                    },
                    {"rows": ir.col("id").eq(1)},
                ),
            )
            assert result.values == {"good": 1}
            assert "unsupported" in result.errors
            assert result.failing_rows is not None
            rows = result.failing_rows.materialize()
            assert rows.rows.column_names == ["id"]
            assert "interval" in rows.left_out["interval"]

    def test_unrepresentable_python_scalar_is_isolated_from_other_metrics(
        self, spark_session: SparkSession
    ) -> None:
        frame = spark_session.sql("SELECT DATE '+10000-01-01' AS date, 7 AS value")
        with SparkRuntime().bind(SparkDataFrame(frame)) as execution:
            result = _measured(
                execution,
                Plan(
                    {
                        "date": ir.minimum(ir.col("date")),
                        "good": ir.maximum(ir.col("value")),
                    }
                ),
            )
            assert result.values == {"good": 7}
            assert typed(result.errors) == {
                "date": (
                    ErrorType.NOT_SUPPORTED,
                    "a Spark result cannot be represented in Python (OverflowError)",
                )
            }

    def test_portable_decimal_precision_is_enforced_and_valid_addition_is_exact(
        self, spark_session: SparkSession
    ) -> None:
        from decimal import Decimal

        frame = spark_session.sql(
            "SELECT CAST('99999999999999999999999999999999999999' AS DECIMAL(38,0)) "
            "AS big, "
            "CAST('1.01' AS DECIMAL(10,2)) AS small"
        )
        with SparkRuntime().bind(SparkDataFrame(frame)) as execution:
            result = _measured(
                execution,
                Plan(
                    {
                        "overflow": ir.maximum(ir.col("big") + ir.col("big")),
                        "exact": ir.maximum(ir.col("small") + ir.lit(Decimal("0.02"))),
                    }
                ),
            )
            assert result.values == {"exact": Decimal("1.03")}
            assert set(result.errors) == {"overflow"}
            assert "exceeding the portable maximum 38" in str(result.errors["overflow"])
