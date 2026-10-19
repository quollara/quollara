"""The value every runtime must compute for each IR aggregation.

Cases are data: a new IR node adds rows to CASES, not new tests.
"""

import itertools
from collections.abc import Callable

import polars as pl
import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.runtime import Plan, Runtime
from quollara.sources import InMemory

LICENCES = pa.table(
    {
        "Licence No.": ["B02-4741962", None, "B02-4807677", None],
        "Ward": [5, 25, None, None],
        "Untyped": [None, None, None, None],
        "Typed": pa.array([None, None, None, None], type=pa.string()),
    }
)


def licences() -> Dataset:
    return InMemory(LICENCES)


def licences_from_polars() -> Dataset:
    """Polars exports strings as Arrow string_view, not string."""
    return InMemory(pl.DataFrame(LICENCES))


def licences_in_batches() -> Dataset:
    batches = LICENCES.to_batches(max_chunksize=1)
    return InMemory(pa.RecordBatchReader.from_batches(LICENCES.schema, batches))


def empty() -> Dataset:
    return InMemory(
        pa.table(
            {
                "a": pa.array([], pa.int64()),
                "flag": pa.array([], pa.bool_()),
                "untyped": pa.nulls(0),
            }
        )
    )


def truth_table() -> Dataset:
    """Every combination of p and q in {true, false, null}: nine rows."""
    values = [True, False, None]
    p, q = zip(*itertools.product(values, values), strict=True)
    return InMemory({"p": list(p), "q": list(q)})


p, q = ir.col("p"), ir.col("q")

CASES = [
    pytest.param(licences, ir.row_count(), 4, id="row_count"),
    pytest.param(empty, ir.row_count(), 0, id="row_count_empty"),
    pytest.param(licences, ir.count(ir.col("Ward")), 2, id="count_skips_nulls"),
    pytest.param(licences, ir.count(ir.col("Untyped")), 0, id="count_untyped_nulls"),
    pytest.param(licences, ir.count(ir.col("Typed")), 0, id="count_typed_nulls"),
    pytest.param(empty, ir.count(ir.col("a")), 0, id="count_empty"),
    pytest.param(
        licences,
        ir.count_where(ir.col("Licence No.").is_null()),
        2,
        id="count_where_is_null",
    ),
    pytest.param(
        licences,
        ir.count_where(ir.col("Licence No.").is_not_null()),
        2,
        id="count_where_is_not_null",
    ),
    pytest.param(
        licences,
        ir.count_where(ir.col("Untyped").is_null()),
        4,
        id="count_where_is_null_untyped",
    ),
    pytest.param(
        licences_in_batches,
        ir.count_where(ir.col("Licence No.").is_null()),
        2,
        id="count_where_across_batches",
    ),
    pytest.param(
        licences_from_polars,
        ir.count_where(ir.col("Licence No.").is_null()),
        2,
        id="count_where_string_view",
    ),
    pytest.param(empty, ir.count_where(ir.col("flag")), 0, id="count_where_empty"),
    pytest.param(
        licences, ir.count_where(ir.col("Untyped")), 0, id="untyped_predicate"
    ),
    pytest.param(licences, ir.count_where(~ir.col("Untyped")), 0, id="not_untyped"),
    pytest.param(
        licences,
        ir.count_where(ir.col("Untyped") | ir.col("Licence No.").is_null()),
        2,
        id="untyped_or_true",
    ),
    pytest.param(
        licences,
        ir.count_where(ir.col("Untyped") & ir.col("Licence No.").is_null()),
        0,
        id="untyped_and_true",
    ),
    pytest.param(
        empty,
        ir.count(~(ir.col("flag").is_null() & ir.col("untyped"))),
        0,
        id="empty_not_of_untyped_and",
    ),
    pytest.param(truth_table, ir.count_where(p), 3, id="boolean_column"),
    pytest.param(truth_table, ir.count_where(p & q), 1, id="and"),
    pytest.param(truth_table, ir.count_where(p | q), 5, id="or"),
    pytest.param(truth_table, ir.count_where(~p), 3, id="not"),
    pytest.param(truth_table, ir.count_where(~(p & q)), 5, id="not_and"),
    pytest.param(truth_table, ir.count_where((p & q).is_null()), 3, id="and_is_null"),
    pytest.param(truth_table, ir.count_where((p | q).is_null()), 3, id="or_is_null"),
]


@pytest.mark.parametrize(("dataset", "metric", "expected"), CASES)
def test_metric_value(
    runtime: Runtime,
    dataset: Callable[[], Dataset],
    metric: ir.Agg,
    expected: int,
) -> None:
    result = runtime.compute(dataset(), Plan(metrics={"m": metric}))

    assert result.errors == {}
    assert result.values == {"m": expected}
    assert type(result.values["m"]) is int


def test_many_metrics_in_one_plan_match_their_individual_values(
    runtime: Runtime,
) -> None:
    metrics = {
        "and": ir.count_where(p & q),
        "or": ir.count_where(p | q),
        "not": ir.count_where(~p),
        "rows": ir.row_count(),
        "non_null_q": ir.count(q),
    }

    result = runtime.compute(truth_table(), Plan(metrics=metrics))

    assert result.values == {"and": 1, "or": 5, "not": 3, "rows": 9, "non_null_q": 6}
    assert result.row_count == 9
