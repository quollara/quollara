"""IR node types: those the IR defines, and some it does not."""

import dataclasses
import inspect
from dataclasses import dataclass

from quollara.core import ir

ABSTRACT_NODES = (ir.Node, ir.Expr, ir.Agg)


CONCRETE_NODES = [
    node
    for _, node in inspect.getmembers(ir, inspect.isclass)
    if issubclass(node, ir.Node)
    and dataclasses.is_dataclass(node)
    and node not in ABSTRACT_NODES
]
"""Every node type the IR defines."""

RUNTIME_NODES = [node for node in CONCRETE_NODES if node is not ir.CountInvalid]
"""Every node type a runtime computes: a run computes ``count_invalid()``."""


@dataclass(frozen=True, slots=True)
class UnknownExpr(ir.Expr):
    """An expression the IR does not define, so nothing gives it a meaning."""


@dataclass(frozen=True, slots=True)
class UnknownAgg(ir.Agg):
    """An aggregation the IR does not define."""
