import itertools
import math
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import polars as pl
import pyarrow as pa
import pytest
from support.runtime import compute

from quollara.core import ir
from quollara.core.dataset import Dataset, SnapshotDataset
from quollara.core.reference import evaluate
from quollara.core.runtime import Plan, Runtime
from quollara.sources import InMemory

from .means import EXTREME_MEANS, TYPED_MEANS
from .values import same, within_mean_accuracy

LICENCES = pa.table(
    {
        "Licence No.": ["B02-4741962", None, "B02-4807677", None],
        "Ward": [5, 25, None, None],
        "Untyped": [None, None, None, None],
        "Typed": pa.array([None, None, None, None], type=pa.string()),
        "Score": [1.5, math.nan, None, 3.0],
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


def categories() -> Dataset:
    """Dictionary-encoded strings, which Polars loads as Categorical."""
    values = pa.array(["A", "B", None, "A"]).dictionary_encode()
    return InMemory(pa.table({"c": values}))


def keys() -> Dataset:
    return InMemory(
        {"k": ["A", "A", None, None, "B"], "n": [1.0, math.nan, None, 3.0, math.nan]}
    )


def postal_codes() -> Dataset:
    return InMemory({"p": ["M5V 2T6", "M5V 2T6\n", None, "m5v 2t6", "é"]})


def issued() -> Dataset:
    """Midnight in Toronto on 2026-01-01 is 05:00 UTC."""
    toronto = ZoneInfo("America/Toronto")
    stamps = [datetime(2026, 1, 1, tzinfo=toronto), None]
    return InMemory(
        pa.table({"t": pa.array(stamps, pa.timestamp("us", tz="America/Toronto"))})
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
    pytest.param(licences, ir.count_where(ir.col("Ward").ge(10)), 1, id="ge"),
    pytest.param(
        licences, ir.count_where(ir.col("Ward").eq(5.0)), 1, id="int_eq_float"
    ),
    pytest.param(
        licences,
        ir.count_where(ir.col("Licence No.").is_in(["B02-4741962", "X"])),
        1,
        id="is_in",
    ),
    pytest.param(
        licences, ir.count_where(ir.col("Ward").is_in([])), 0, id="is_in_empty"
    ),
    pytest.param(
        licences, ir.count_where(ir.col("Ward").between(1, 10)), 1, id="between"
    ),
    pytest.param(
        licences, ir.count_where(ir.col("Score").gt(2)), 2, id="nan_is_largest"
    ),
    pytest.param(
        licences,
        ir.count_where(ir.col("Score").eq(ir.col("Score"))),
        3,
        id="nan_equals_nan",
    ),
    pytest.param(
        licences, ir.count_where(ir.col("Untyped").eq("x")), 0, id="untyped_compare"
    ),
    pytest.param(
        categories, ir.count_where(ir.col("c").is_in(["A"])), 2, id="categorical_is_in"
    ),
    pytest.param(
        categories, ir.count_where(ir.col("c").lt("B")), 2, id="categorical_order"
    ),
    pytest.param(
        issued,
        ir.count_where(ir.col("t").eq(datetime(2026, 1, 1, 5, tzinfo=UTC))),
        1,
        id="same_instant_other_zone",
    ),
    pytest.param(
        postal_codes,
        ir.count_where(ir.col("p").matches("^M5V 2T6$")),
        1,
        id="dollar_excludes_trailing_newline",
    ),
    pytest.param(
        postal_codes,
        ir.count_where(ir.col("p").matches("^[Mm]5[Vv]")),
        3,
        id="explicit_letter_cases",
    ),
    pytest.param(
        postal_codes,
        ir.count_where(ir.col("p").str_len().eq(1)),
        1,
        id="length_in_code_points",
    ),
    pytest.param(
        categories,
        ir.count_where(ir.col("c").matches("^A$")),
        2,
        id="categorical_matches",
    ),
    pytest.param(
        licences,
        ir.count_where(ir.col("Untyped").matches("A")),
        0,
        id="untyped_matches",
    ),
    pytest.param(
        keys, ir.count_where(ir.is_duplicated(ir.col("k"))), 2, id="null_keys_not_dups"
    ),
    pytest.param(
        keys, ir.count_where(ir.is_duplicated(ir.col("n"))), 2, id="nan_keys_are_dups"
    ),
    pytest.param(
        keys,
        ir.count_where(ir.is_duplicated(ir.col("k"), ir.col("n"))),
        0,
        id="composite_key",
    ),
    pytest.param(keys, ir.n_unique(ir.col("k")), 2, id="n_unique_skips_null"),
    pytest.param(truth_table, ir.count_where(p), 3, id="boolean_column"),
    pytest.param(truth_table, ir.count_where(p & q), 1, id="and"),
    pytest.param(truth_table, ir.count_where(p | q), 5, id="or"),
    pytest.param(truth_table, ir.count_where(~p), 3, id="not"),
    pytest.param(truth_table, ir.count_where(~(p & q)), 5, id="not_and"),
    pytest.param(truth_table, ir.count_where((p & q).is_null()), 3, id="and_is_null"),
    pytest.param(truth_table, ir.count_where((p | q).is_null()), 3, id="or_is_null"),
]


VALUE_CASES = [
    pytest.param(keys, ir.maximum(ir.col("n")), math.nan, id="max_with_nan"),
    pytest.param(keys, ir.minimum(ir.col("n")), 1.0, id="min_with_nan"),
    pytest.param(keys, ir.minimum(ir.col("k")), "A", id="min_of_strings"),
    pytest.param(licences, ir.mean(ir.col("Ward")), 15.0, id="mean_of_integers"),
    pytest.param(licences, ir.mean(ir.col("Untyped")), None, id="mean_of_untyped"),
    pytest.param(licences, ir.maximum(ir.col("Untyped")), None, id="max_of_untyped"),
    pytest.param(empty, ir.maximum(ir.col("a")), None, id="max_of_empty"),
    pytest.param(categories, ir.minimum(ir.col("c")), "A", id="min_of_categorical"),
]


class TestAggregations:
    @pytest.mark.parametrize(("dataset", "metric", "expected"), CASES)
    def test_metric_value(
        self,
        runtime: Runtime,
        dataset: Callable[[], Dataset],
        metric: ir.Agg,
        expected: int,
    ) -> None:
        result = compute(runtime, dataset(), Plan(metrics={"m": metric}))

        assert result.errors == {}
        assert result.values == {"m": expected}
        assert type(result.values["m"]) is int

    def test_many_metrics_in_one_plan_match_their_individual_values(
        self,
        runtime: Runtime,
    ) -> None:
        metrics = {
            "and": ir.count_where(p & q),
            "or": ir.count_where(p | q),
            "not": ir.count_where(~p),
            "rows": ir.row_count(),
            "non_null_q": ir.count(q),
        }

        result = compute(runtime, truth_table(), Plan(metrics=metrics))

        assert result.values == {
            "and": 1,
            "or": 5,
            "not": 3,
            "rows": 9,
            "non_null_q": 6,
        }
        assert result.row_count == 9

    @pytest.mark.parametrize(("dataset", "metric", "expected"), VALUE_CASES)
    def test_aggregation_value(
        self,
        runtime: Runtime,
        dataset: Callable[[], Dataset],
        metric: ir.Agg,
        expected: object,
    ) -> None:
        source = dataset()
        assert isinstance(source, SnapshotDataset)
        table = source.snapshot().table
        result = compute(runtime, table, Plan(metrics={"m": metric}))

        assert result.errors == {}
        if isinstance(metric, ir.Mean):
            rows = table.to_pylist()
            values = (evaluate(metric.operand, rows, i) for i in range(len(rows)))
            assert within_mean_accuracy(result.values["m"], values)
        else:
            assert same(result.values["m"], expected)

    @pytest.mark.parametrize(("values", "expected"), EXTREME_MEANS)
    def test_mean_of_extreme_values(
        self, runtime: Runtime, values: list[float | None], expected: float
    ) -> None:
        dataset = InMemory(pa.table({"x": pa.array(values, pa.float64())}))

        result = compute(runtime, dataset, Plan(metrics={"m": ir.mean(ir.col("x"))}))

        assert result.errors == {}
        assert within_mean_accuracy(result.values["m"], values)

    @pytest.mark.parametrize(("dtype", "values"), TYPED_MEANS)
    @pytest.mark.parametrize("chunk_size", [1, 100])
    @pytest.mark.parametrize("reverse", [False, True])
    def test_numeric_storage_types_meet_the_mean_accuracy(
        self,
        runtime: Runtime,
        dtype: pa.DataType,
        values: list[object],
        chunk_size: int,
        reverse: bool,
    ) -> None:
        table = pa.table({"x": pa.array(values[::-1] if reverse else values, dtype)})
        table = pa.Table.from_batches(
            table.to_batches(max_chunksize=chunk_size), schema=table.schema
        )
        result = compute(runtime, table, Plan({"m": ir.mean(ir.col("x"))}))

        assert result.errors == {}
        assert within_mean_accuracy(result.values["m"], table.column("x").to_pylist())

    def test_a_mean_whose_sums_overflow_meets_the_accuracy_on_every_run(
        self, runtime: Runtime
    ) -> None:
        values = [1e308, 1e308, -1e308, -1e308]
        plan = Plan(metrics={"m": ir.mean(ir.col("x"))})

        means = {
            compute(runtime, InMemory(pa.table({"x": values})), plan).values["m"]
            for _ in range(20)
        }

        assert all(math.isfinite(mean) for mean in means)
        assert all(within_mean_accuracy(mean, values) for mean in means)

    @pytest.mark.parametrize("count", [1, 2, 3, 7, 31, 257])
    @pytest.mark.parametrize("sign", [1, -1])
    @pytest.mark.parametrize("chunk_size", [1, 300])
    def test_means_at_the_finite_limit_stay_finite(
        self, runtime: Runtime, count: int, sign: int, chunk_size: int
    ) -> None:
        values = [sign * sys.float_info.max] * count + [None]
        table = pa.table({"x": values})
        table = pa.Table.from_batches(
            table.to_batches(max_chunksize=chunk_size), schema=table.schema
        )
        result = compute(runtime, table, Plan({"mean": ir.mean(ir.col("x"))}))

        assert result.errors == {}
        assert math.isfinite(result.values["mean"])
        assert within_mean_accuracy(result.values["mean"], values)
