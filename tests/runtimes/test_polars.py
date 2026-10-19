import dataclasses
import inspect

import pytest

from quollara.core import ir
from quollara.core.runtime import Plan
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import InMemory

ABSTRACT_NODES = (ir.Node, ir.Expr, ir.Agg)
CONCRETE_NODES = [
    node
    for _, node in inspect.getmembers(ir, inspect.isclass)
    if issubclass(node, ir.Node)
    and dataclasses.is_dataclass(node)
    and node not in ABSTRACT_NODES
]


def test_name_is_polars() -> None:
    assert PolarsRuntime().name == "polars"


def test_concrete_nodes_are_discovered() -> None:
    assert ir.Col in CONCRETE_NODES
    assert ir.CountWhere in CONCRETE_NODES


@pytest.mark.parametrize("node_type", CONCRETE_NODES, ids=lambda n: n.__name__)
def test_supports_every_node_defined_in_the_ir(node_type: type[ir.Node]) -> None:
    assert PolarsRuntime().supports(node_type)


@pytest.mark.parametrize("node_type", ABSTRACT_NODES, ids=lambda n: n.__name__)
def test_does_not_support_abstract_base_nodes(node_type: type[ir.Node]) -> None:
    assert not PolarsRuntime().supports(node_type)


def test_pattern_the_engine_rejects_is_an_error_for_that_metric() -> None:
    dataset = InMemory({"p": ["aaa", None]})
    plan = Plan(
        metrics={
            "bad": ir.count_where(ir.col("p").matches("a{,3}")),
            "rows": ir.row_count(),
        }
    )

    result = PolarsRuntime().compute(dataset, plan)

    assert result.values == {"rows": 2}
    assert result.errors["bad"].startswith("polars cannot compile pattern 'a{,3}': ")
