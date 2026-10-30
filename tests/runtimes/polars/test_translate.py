import math

import polars as pl
import pyarrow as pa
import pytest
from support.nodes import CONCRETE_NODES, RUNTIME_NODES, UnknownAgg, UnknownExpr

from quollara.core import ir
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
