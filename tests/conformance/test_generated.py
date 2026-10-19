"""Properties every runtime must satisfy on generated tables and metrics."""

import datetime
import decimal
import zoneinfo

import pyarrow as pa
import pytest
from hypothesis import given
from hypothesis import strategies as st

from quollara.core import ir, typecheck
from quollara.core.errors import IRTypeError
from quollara.core.runtime import Plan, Runtime
from quollara.sources import InMemory

from .reference import aggregate
from .strategies import aggregations, ill_typed_aggregations, tables
from .values import same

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

    result = runtime.compute(InMemory(table), plan)

    assert result.errors == {}
    expected = {key: aggregate(m, rows) for key, m in plan.metrics.items()}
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

    result = runtime.compute(InMemory(table), Plan(metrics={"m": metric}))

    assert result.values == {}
    assert result.errors == {"m": str(excinfo.value)}


@given(table=tables(), metric=aggregations)
def test_generated_metrics_are_well_typed(table: pa.Table, metric: ir.Agg) -> None:
    assert isinstance(typecheck.check(metric, table.schema), typecheck.TypeFamily)


@given(metric=aggregations)
def test_rendering_rebuilds_the_same_tree(metric: ir.Agg) -> None:
    assert eval(str(metric), BUILDERS) == metric
