"""Expression IR: the vocabulary rules use to describe what to compute.

Nodes only describe computations. Runtimes translate them into engine-specific
expressions, so a rule written once runs on every runtime that supports its
nodes.

Every node is an immutable dataclass that compares and hashes by value, so
expression trees can be compared in tests and used as dictionary keys.
``str(node)`` renders a node as the builder code that creates it, for use in
messages and reports; ``repr(node)`` shows the dataclass form.

There are two kinds of node:

- :class:`Expr` nodes are row expressions, evaluated once per row.
- :class:`Agg` nodes are aggregations, which reduce a dataset to one value.

Null semantics follow SQL three-valued (Kleene) logic, which Polars, Spark,
and SQL engines share:

- An operation on a null input yields null.
- ``false & null`` is false, and ``true | null`` is true.
- :class:`CountWhere` counts only rows where the predicate is true; a null
  predicate is not counted.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass
from typing import NoReturn


@dataclass(frozen=True, slots=True)
class Node:
    """Base class of every IR node."""

    def __bool__(self) -> NoReturn:
        """Refuses truth testing, which would silently build the wrong tree.

        Python's ``and``, ``or``, and ``not`` call ``bool()`` on their operands
        instead of building an expression, so ``a and b`` would quietly return
        ``b``.

        Raises:
            TypeError: Always.
        """
        raise TypeError(
            "IR nodes have no truth value; use &, | and ~ instead of and, or, not"
        )


@dataclass(frozen=True, slots=True)
class Expr(Node):
    """Base class of row expressions, evaluated once per row."""

    def __and__(self, other: Expr) -> And:
        """Returns ``self AND other``, written ``a & b``."""
        if not isinstance(other, Expr):
            return NotImplemented
        return And(self, other)

    def __or__(self, other: Expr) -> Or:
        """Returns ``self OR other``, written ``a | b``."""
        if not isinstance(other, Expr):
            return NotImplemented
        return Or(self, other)

    def __invert__(self) -> Not:
        """Returns ``NOT self``, written ``~a``."""
        return Not(self)

    def is_null(self) -> IsNull:
        """Returns an expression that is true where this expression is null."""
        return IsNull(self)

    def is_not_null(self) -> Not:
        """Returns an expression that is true where this expression is not null."""
        return Not(IsNull(self))


@dataclass(frozen=True, slots=True)
class Col(Expr):
    """A reference to a column by name.

    Attributes:
        name: The column name, exactly as it appears in the dataset. Any
            non-empty string is allowed, including spaces and punctuation.
    """

    name: str

    def __post_init__(self) -> None:
        """Validates the column name.

        Raises:
            ValueError: If the name is empty.
        """
        if not self.name:
            raise ValueError("column name must be a non-empty string")

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"col({self.name!r})"


@dataclass(frozen=True, slots=True)
class IsNull(Expr):
    """True where the operand is null, false otherwise; never null itself.

    Attributes:
        operand: The expression to test.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.operand)}.is_null()"


@dataclass(frozen=True, slots=True)
class Not(Expr):
    """Logical negation of a boolean expression; null stays null.

    Attributes:
        operand: The boolean expression to negate.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        if isinstance(self.operand, IsNull):
            return f"{_receiver(self.operand.operand)}.is_not_null()"
        return f"~{_operand(self.operand)}"


@dataclass(frozen=True, slots=True)
class And(Expr):
    """Logical conjunction of two boolean expressions.

    Attributes:
        left: The first operand.
        right: The second operand.
    """

    left: Expr
    right: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_operand(self.left)} & {_operand(self.right)}"


@dataclass(frozen=True, slots=True)
class Or(Expr):
    """Logical disjunction of two boolean expressions.

    Attributes:
        left: The first operand.
        right: The second operand.
    """

    left: Expr
    right: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_operand(self.left)} | {_operand(self.right)}"


@dataclass(frozen=True, slots=True)
class Agg(Node):
    """Base class of aggregations, which reduce a dataset to one value."""


@dataclass(frozen=True, slots=True)
class RowCount(Agg):
    """The number of rows in the dataset, including rows with nulls."""

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return "row_count()"


@dataclass(frozen=True, slots=True)
class Count(Agg):
    """The number of rows where the operand is not null.

    Attributes:
        operand: The expression whose non-null values are counted.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"count({self.operand})"


@dataclass(frozen=True, slots=True)
class CountWhere(Agg):
    """The number of rows where the predicate is true.

    Rows where the predicate is false or null are not counted.

    Attributes:
        predicate: A boolean expression.
    """

    predicate: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"count_where({self.predicate})"


def _operand(node: Node) -> str:
    """Renders an operand of ~, & or |, parenthesizing & and |."""
    return f"({node})" if isinstance(node, (And, Or)) else str(node)


def _receiver(node: Node) -> str:
    """Renders a node that a method is called on, parenthesizing operators."""
    return f"({node})" if isinstance(node, (And, Or, Not)) else str(node)


def col(name: str) -> Col:
    """Returns a reference to the column ``name``.

    Args:
        name: The column name, exactly as it appears in the dataset.

    Raises:
        ValueError: If the name is empty.
    """
    return Col(name)


def row_count() -> RowCount:
    """Returns an aggregation counting every row in the dataset."""
    return RowCount()


def count(operand: Expr) -> Count:
    """Returns an aggregation counting rows where ``operand`` is not null.

    Args:
        operand: The expression whose non-null values are counted.
    """
    return Count(operand)


def count_where(predicate: Expr) -> CountWhere:
    """Returns an aggregation counting rows where ``predicate`` is true.

    Args:
        predicate: A boolean expression. Rows where it is null are not counted.
    """
    return CountWhere(predicate)


def walk(node: Node) -> Iterator[Node]:
    """Yields ``node`` and all of its descendants in pre-order.

    Children are found through the node's dataclass fields, including tuples of
    nodes, so new node types need no traversal code.

    Args:
        node: The root of the tree to traverse.

    Yields:
        Each node in the tree, parents before children, left to right.
    """
    yield node
    for field in dataclasses.fields(node):
        value = getattr(node, field.name)
        children = value if isinstance(value, tuple) else (value,)
        for child in children:
            if isinstance(child, Node):
                yield from walk(child)


def referenced_columns(*nodes: Node) -> tuple[str, ...]:
    """Returns the names of the columns that ``nodes`` reference.

    Args:
        *nodes: The expression trees to inspect.

    Returns:
        Each referenced column name once, in order of first appearance.
    """
    names = dict.fromkeys(
        node.name for root in nodes for node in walk(root) if isinstance(node, Col)
    )
    return tuple(names)
