import pyarrow as pa
import pytest
from support.nodes import CONCRETE_NODES, UnknownAgg, UnknownExpr

from quollara.core import ir
from quollara.runtimes.polars._translate import UnsupportedNodeError, to_polars


class TestToPolars:
    def test_concrete_nodes_are_discovered(self) -> None:
        assert ir.Col in CONCRETE_NODES
        assert ir.CountWhere in CONCRETE_NODES

    @pytest.mark.parametrize("node_type", CONCRETE_NODES, ids=lambda n: n.__name__)
    def test_every_node_defined_in_the_ir_has_a_translation(
        self,
        node_type: type[ir.Node],
    ) -> None:
        assert to_polars.dispatch(node_type) is not to_polars.dispatch(ir.Node)

    @pytest.mark.parametrize(
        "node", [UnknownExpr(), UnknownAgg()], ids=lambda n: type(n).__name__
    )
    def test_a_node_of_another_type_is_refused(self, node: ir.Node) -> None:
        name = type(node).__name__

        with pytest.raises(
            UnsupportedNodeError,
            match=f"^polars runtime does not support IR node '{name}'$",
        ):
            to_polars(node, pa.schema([]))
