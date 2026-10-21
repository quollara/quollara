import dataclasses
import inspect

import pytest

from quollara.core import ir
from quollara.runtimes.polars._translate import can_translate

ABSTRACT_NODES = (ir.Node, ir.Expr, ir.Agg)


CONCRETE_NODES = [
    node
    for _, node in inspect.getmembers(ir, inspect.isclass)
    if issubclass(node, ir.Node)
    and dataclasses.is_dataclass(node)
    and node not in ABSTRACT_NODES
]


class TestToPolars:
    def test_concrete_nodes_are_discovered(self) -> None:
        assert ir.Col in CONCRETE_NODES
        assert ir.CountWhere in CONCRETE_NODES

    @pytest.mark.parametrize("node_type", CONCRETE_NODES, ids=lambda n: n.__name__)
    def test_every_node_defined_in_the_ir_has_a_translation(
        self,
        node_type: type[ir.Node],
    ) -> None:
        assert can_translate(node_type)

    @pytest.mark.parametrize("node_type", ABSTRACT_NODES, ids=lambda n: n.__name__)
    def test_abstract_base_nodes_have_no_translation(
        self, node_type: type[ir.Node]
    ) -> None:
        assert not can_translate(node_type)
