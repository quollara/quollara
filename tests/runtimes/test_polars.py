import pytest

from quollara.core import ir
from quollara.runtimes.polars import PolarsRuntime


def test_name_is_polars() -> None:
    assert PolarsRuntime().name == "polars"


@pytest.mark.parametrize(
    "node_type",
    [ir.Col, ir.IsNull, ir.Not, ir.And, ir.Or, ir.RowCount, ir.Count, ir.CountWhere],
)
def test_supports_every_increment_one_node(node_type: type[ir.Node]) -> None:
    assert PolarsRuntime().supports(node_type)


@pytest.mark.parametrize("node_type", [ir.Node, ir.Expr, ir.Agg])
def test_does_not_support_abstract_base_nodes(node_type: type[ir.Node]) -> None:
    assert not PolarsRuntime().supports(node_type)
