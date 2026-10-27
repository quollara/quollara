import pyarrow as pa
from hypothesis import example, given
from hypothesis import strategies as st
from support.runtime import compute, holdable

from quollara.core import arrow, ir, typecheck
from quollara.core.reference import aggregate, evaluate, failing_positions, rows_where
from quollara.core.runtime import Plan, Runtime

from .strategies import (
    aggregations,
    mean_tables,
    predicates,
    row_predicates,
    tables,
)
from .values import same, same_rows, within_mean_accuracy


class TestGeneratedPlans:
    @given(table=mean_tables())
    def test_means_meet_the_accuracy_over_the_numeric_storage_ranges(
        self, runtime: Runtime, table: pa.Table
    ) -> None:
        result = compute(runtime, table, Plan({"mean": ir.mean(ir.col("x"))}))

        assert result.errors == {}
        assert within_mean_accuracy(
            result.values["mean"], table.column("x").to_pylist()
        )

    @given(table=tables(), metrics=st.lists(aggregations, min_size=1, max_size=4))
    def test_runtime_matches_the_reference(
        self, runtime: Runtime, table: pa.Table, metrics: list[ir.Agg]
    ) -> None:
        plan = Plan(metrics={f"m{i}": metric for i, metric in enumerate(metrics)})
        table = holdable(runtime, table, plan)
        rows = table.to_pylist()

        result = compute(runtime, table, plan)

        assert result.errors == {}
        resolved = {
            key: typecheck.resolve(m, table.schema) for key, m in plan.metrics.items()
        }
        assert result.values.keys() == resolved.keys()
        for key, metric in resolved.items():
            if isinstance(metric, ir.Mean):
                values = (evaluate(metric.operand, rows, i) for i in range(len(rows)))
                assert within_mean_accuracy(result.values[key], values), str(metric)
            else:
                expected = aggregate(metric, rows)
                assert same(result.values[key], expected), (str(metric), expected)
        assert result.row_count == len(rows)

    @given(
        table=tables(),
        conditions=st.lists(predicates, min_size=1, max_size=3),
        limit=st.none() | st.integers(0, 2),
    )
    # Polars simplifies x & ~x to false in filters, which once made the rows
    # captured differ from the count.
    @example(
        table=pa.table({"bool": pa.array([None, True, False], pa.bool_())}),
        conditions=[(ir.col("bool") & ~ir.col("bool")).is_null()],
        limit=None,
    )
    def test_runtime_captures_the_reference_failing_rows(
        self,
        runtime: Runtime,
        table: pa.Table,
        conditions: list[ir.Expr],
        limit: int | None,
    ) -> None:
        keys = {f"f{i}": condition for i, condition in enumerate(conditions)}
        plan = Plan(metrics={}, failing_rows=keys, failing_rows_limit=limit)
        table = holdable(runtime, table, plan)
        rows = table.to_pylist()

        result = compute(runtime, table, plan)

        assert result.errors == {}
        failing = result.failing_rows
        assert failing is not None
        assert failing.rows.schema == table.schema
        expected = {
            k: failing_positions(typecheck.resolve(c, table.schema), rows, limit)
            for k, c in keys.items()
        }
        assert failing.rows.num_rows == len({p for ps in expected.values() for p in ps})
        for key, positions in expected.items():
            captured = arrow.take(failing.rows, failing.indices[key]).to_pylist()
            assert same_rows(captured, [rows[p] for p in positions]), str(keys[key])

    @given(
        table=tables(),
        scope=predicates,
        metrics=st.lists(aggregations, min_size=1, max_size=3),
        conditions=st.lists(predicates, max_size=2),
    )
    def test_a_scope_computes_as_if_the_table_held_only_its_rows(
        self,
        runtime: Runtime,
        table: pa.Table,
        scope: ir.Expr,
        metrics: list[ir.Agg],
        conditions: list[ir.Expr],
    ) -> None:
        measured = {f"m{i}": metric for i, metric in enumerate(metrics)}
        keys = {f"f{i}": condition for i, condition in enumerate(conditions)}
        plan = Plan(
            metrics={**measured, "rows": ir.row_count()},
            failing_rows=keys,
            scopes=dict.fromkeys([*measured, "rows", *keys], scope),
        )
        table = holdable(runtime, table, plan)
        rows = table.to_pylist()
        in_scope = rows_where(typecheck.resolve(scope, table.schema), rows)
        subset = [rows[i] for i in in_scope]

        result = compute(runtime, table, plan)

        assert result.errors == {}
        assert result.row_count == len(rows)
        assert result.values["rows"] == len(subset)
        for key, metric in measured.items():
            resolved = typecheck.resolve(metric, table.schema)
            if isinstance(resolved, ir.Mean):
                values = (
                    evaluate(resolved.operand, subset, i) for i in range(len(subset))
                )
                assert within_mean_accuracy(result.values[key], values), str(metric)
            else:
                assert same(result.values[key], aggregate(resolved, subset)), str(
                    metric
                )
        if keys:
            failing = result.failing_rows
            assert failing is not None
            for key, condition in keys.items():
                resolved_condition = typecheck.resolve(condition, table.schema)
                positions = [
                    in_scope[p]
                    for p in failing_positions(resolved_condition, subset, None)
                ]
                captured = arrow.take(failing.rows, failing.indices[key]).to_pylist()
                assert same_rows(captured, [rows[p] for p in positions]), str(condition)

    # Fewer parts than the scope property: each must suit the engine, and
    # the property is about the rows the condition selects.
    @given(
        table=tables(),
        where=row_predicates,
        metrics=st.lists(aggregations, min_size=1, max_size=2),
        conditions=st.lists(predicates, max_size=1),
    )
    def test_a_suite_where_computes_as_if_the_table_held_only_its_rows(
        self,
        runtime: Runtime,
        table: pa.Table,
        where: ir.Expr,
        metrics: list[ir.Agg],
        conditions: list[ir.Expr],
    ) -> None:
        measured = {f"m{i}": metric for i, metric in enumerate(metrics)}
        keys = {f"f{i}": condition for i, condition in enumerate(conditions)}
        plan = Plan(metrics={**measured, "rows": ir.row_count()}, failing_rows=keys)
        table = holdable(runtime, table, plan, where)
        rows = table.to_pylist()
        selected = rows_where(typecheck.resolve(where, table.schema), rows)
        subset = [rows[i] for i in selected]

        result = compute(runtime, table, plan, where)

        assert result.errors == {}
        assert result.row_count == result.values["rows"] == len(subset)
        for key, metric in measured.items():
            resolved = typecheck.resolve(metric, table.schema)
            if isinstance(resolved, ir.Mean):
                values = (
                    evaluate(resolved.operand, subset, i) for i in range(len(subset))
                )
                assert within_mean_accuracy(result.values[key], values), str(metric)
            else:
                assert same(result.values[key], aggregate(resolved, subset)), str(
                    metric
                )
        if keys:
            failing = result.failing_rows
            assert failing is not None
            for key, condition in keys.items():
                resolved_condition = typecheck.resolve(condition, table.schema)
                positions = failing_positions(resolved_condition, subset, None)
                captured = arrow.take(failing.rows, failing.indices[key]).to_pylist()
                assert same_rows(captured, [subset[p] for p in positions]), str(
                    condition
                )
