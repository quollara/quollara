import math

import polars as pl
import pyarrow as pa
import pytest
from support.nodes import CONCRETE_NODES, RUNTIME_NODES, UnknownAgg, UnknownExpr

from quollara.core import ir, reference
from quollara.runtimes.polars._translate import (
    UnsupportedNodeError,
    to_polars,
    translate,
)


class TestTranslate:
    def test_float32_mean_keeps_float64_precision(self) -> None:
        table = pa.table({"x": pa.array([16777216, 1], type=pa.float32())})
        expression = translate(ir.mean(ir.col("x")), table.schema)

        result = pl.DataFrame(table).lazy().select(expression).collect()

        assert result.item() == 8388608.5
        assert result.dtypes == [pl.Float64]

    def test_near_preserves_float32_values_before_subtraction(self) -> None:
        table = pa.table({"x": pa.array([16777216.0], type=pa.float32())})
        expression = translate(ir.col("x").near(16777217.0, within=0.5), table.schema)

        assert pl.DataFrame(table).select(expression).item() is False

    def test_near_keeps_total_nan_equality_and_null_propagation(self) -> None:
        table = pa.table(
            {
                "a": [math.nan, math.nan, math.inf, math.inf, None, 1.0],
                "b": [math.nan, 1.0, math.inf, -math.inf, 1.0, None],
            }
        )
        expression = translate(ir.col("a").near(ir.col("b"), within=0.1), table.schema)

        assert pl.DataFrame(table).select(expression).to_series().to_list() == [
            True,
            False,
            True,
            False,
            None,
            None,
        ]

    @pytest.mark.parametrize(
        "node", [UnknownExpr(), UnknownAgg()], ids=lambda n: type(n).__name__
    )
    def test_a_node_of_another_type_is_refused(self, node: ir.Node) -> None:
        name = type(node).__name__

        with pytest.raises(
            UnsupportedNodeError,
            match=f"^polars runtime does not support IR node '{name}'$",
        ):
            translate(node, pa.schema([]))


class TestMarkedColumns:
    def test_a_marker_is_missing_and_a_kind_applies_only_to_its_type(self) -> None:
        table = pa.table(
            {"price": [1.5, math.nan, -999.0, None], "status": ["a", "", "N/A", None]}
        )
        price = ir.Col(
            "price", missing=ir.Markers(nan=True, empty=True, values=(-999,))
        )
        status = ir.Col(
            "status", missing=ir.Markers(nan=True, empty=True, values=("N/A",))
        )
        frame = pl.from_arrow(table)
        assert isinstance(frame, pl.DataFrame)

        seen = frame.select(
            translate(price.is_null(), table.schema).alias("price"),
            translate(status.is_null(), table.schema).alias("status"),
        )

        assert seen["price"].to_list() == [False, True, True, True]
        assert seen["status"].to_list() == [False, True, True, True]


class TestToPolars:
    def test_concrete_nodes_are_discovered(self) -> None:
        assert ir.Col in CONCRETE_NODES
        assert ir.CountWhere in CONCRETE_NODES

    @pytest.mark.parametrize("node_type", RUNTIME_NODES, ids=lambda n: n.__name__)
    def test_every_node_defined_in_the_ir_has_a_translation(
        self,
        node_type: type[ir.Node],
    ) -> None:
        assert to_polars.dispatch(node_type) is not to_polars.dispatch(ir.Node)


class TestParse:
    @pytest.mark.parametrize(
        ("data_type", "texts"),
        [
            (pa.int64(), ["5", " 7", "N/A", None, "0x10"]),
            (pa.float64(), ["1.5", "inf", "1,5", None]),
            (pa.date32(), ["2025-01-02", "2025-13-01", None]),
            (pa.timestamp("us", tz="UTC"), ["2025-01-02T03:04Z", "2025-01-02", None]),
            (pa.time64("us"), ["03:04", "25:00", None]),
        ],
        ids=["int64", "float64", "date32", "timestamp", "time"],
    )
    def test_reads_text_as_the_reference_does_and_fails_where_it_fails(
        self, data_type: pa.DataType, texts: list[str | None]
    ) -> None:
        table = pa.table({"t": pa.array(texts, pa.string())})
        parsed = ir.col("t").parse(data_type)
        rows = table.to_pylist()
        frame = pl.from_arrow(table)
        assert isinstance(frame, pl.DataFrame)

        failed = frame.select(translate(ir.fails(parsed), table.schema)).to_series()
        values = frame.select(translate(parsed, table.schema)).to_series().to_arrow()

        for index in range(len(rows)):
            try:
                expected = reference.evaluate(parsed, rows, index)
            except reference.RowFailure:
                assert failed[index] is True
                continue
            assert failed[index] is False
            assert values.cast(data_type)[index].as_py() == expected
