"""Properties every runtime must satisfy on generated tables and metrics."""

import datetime
import decimal
import zoneinfo

import pyarrow as pa
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from support.runtime import compute

from quollara.core import arrow, ir, typecheck
from quollara.core.errors import IRTypeError
from quollara.core.reference import aggregate, failing_positions, rows_where
from quollara.core.runtime import Plan, Runtime

from .strategies import aggregations, ill_typed_aggregations, predicates, tables
from .values import same, same_rows

BUILDERS = {
    "col": ir.col,
    "lit": ir.lit,
    "row_count": ir.row_count,
    "count": ir.count,
    "count_where": ir.count_where,
    "is_duplicated": ir.is_duplicated,
    "n_unique": ir.n_unique,
    "minimum": ir.minimum,
    "maximum": ir.maximum,
    "mean": ir.mean,
    "datetime": datetime,
    "zoneinfo": zoneinfo,
    "Decimal": decimal.Decimal,
}


@given(table=tables(), metrics=st.lists(aggregations, min_size=1, max_size=4))
def test_runtime_matches_the_reference(
    runtime: Runtime, table: pa.Table, metrics: list[ir.Agg]
) -> None:
    plan = Plan(metrics={f"m{i}": metric for i, metric in enumerate(metrics)})
    rows = table.to_pylist()

    result = compute(runtime, table, plan)

    assert result.errors == {}
    expected = {
        key: aggregate(typecheck.resolve(m, table.schema), rows)
        for key, m in plan.metrics.items()
    }
    assert result.values.keys() == expected.keys()
    for key, value in expected.items():
        assert same(result.values[key], value), (str(plan.metrics[key]), value)
    assert result.row_count == len(rows)


@given(table=tables(), metric=ill_typed_aggregations())
def test_runtime_reports_the_type_checkers_message(
    runtime: Runtime, table: pa.Table, metric: ir.Agg
) -> None:
    with pytest.raises(IRTypeError) as excinfo:
        typecheck.check(metric, table.schema)

    result = compute(runtime, table, Plan(metrics={"m": metric}))

    assert result.values == {}
    assert result.errors == {"m": str(excinfo.value)}


@given(table=tables(), metric=aggregations)
def test_generated_metrics_are_well_typed(table: pa.Table, metric: ir.Agg) -> None:
    assert isinstance(typecheck.check(metric, table.schema), typecheck.TypeFamily)


@given(metric=aggregations)
def test_rendering_rebuilds_the_same_tree(metric: ir.Agg) -> None:
    assert eval(str(metric), BUILDERS) == metric


@given(
    table=tables(),
    conditions=st.lists(predicates, min_size=1, max_size=3),
    limit=st.none() | st.integers(0, 2),
)
# Acceptance finding B6, found by a thorough run: Polars simplified x & ~x to
# false in filters, so the rows captured did not match the count.
@example(
    table=pa.table({"bool": pa.array([None, True, False], pa.bool_())}),
    conditions=[(ir.col("bool") & ~ir.col("bool")).is_null()],
    limit=None,
)
def test_runtime_captures_the_reference_failing_rows(
    runtime: Runtime, table: pa.Table, conditions: list[ir.Expr], limit: int | None
) -> None:
    keys = {f"f{i}": condition for i, condition in enumerate(conditions)}
    plan = Plan(metrics={}, failing_rows=keys, failing_rows_limit=limit)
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
    rows = table.to_pylist()
    in_scope = rows_where(typecheck.resolve(scope, table.schema), rows)
    subset = [rows[i] for i in in_scope]

    result = compute(runtime, table, plan)

    assert result.errors == {}
    assert result.row_count == len(rows)
    assert result.values["rows"] == len(subset)
    for key, metric in measured.items():
        resolved = typecheck.resolve(metric, table.schema)
        assert same(result.values[key], aggregate(resolved, subset)), str(metric)
    if keys:
        failing = result.failing_rows
        assert failing is not None
        for key, condition in keys.items():
            resolved_condition = typecheck.resolve(condition, table.schema)
            positions = [
                in_scope[p] for p in failing_positions(resolved_condition, subset, None)
            ]
            captured = arrow.take(failing.rows, failing.indices[key]).to_pylist()
            assert same_rows(captured, [rows[p] for p in positions]), str(condition)
