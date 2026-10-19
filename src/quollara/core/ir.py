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

Numbers are compared in a total order: NaN equals NaN and is greater than
every other number, as in Polars comparisons, Postgres, Spark, and DuckDB.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import NoReturn

type LiteralValue = (
    bool | int | float | Decimal | str | date | datetime | time | timedelta
)
"""Python values that can appear as literals in expressions."""

_LITERAL_TYPES = (bool, int, float, Decimal, str, date, time, timedelta)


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

    def eq(self, other: Expr | LiteralValue) -> Compare:
        """Returns an expression that is true where this equals ``other``."""
        return Compare(CompareOp.EQ, self, _as_expr(other))

    def ne(self, other: Expr | LiteralValue) -> Compare:
        """Returns an expression that is true where this differs from ``other``."""
        return Compare(CompareOp.NE, self, _as_expr(other))

    def lt(self, other: Expr | LiteralValue) -> Compare:
        """Returns an expression that is true where this is less than ``other``."""
        return Compare(CompareOp.LT, self, _as_expr(other))

    def le(self, other: Expr | LiteralValue) -> Compare:
        """Returns an expression that is true where this is at most ``other``."""
        return Compare(CompareOp.LE, self, _as_expr(other))

    def gt(self, other: Expr | LiteralValue) -> Compare:
        """Returns an expression that is true where this is greater than ``other``."""
        return Compare(CompareOp.GT, self, _as_expr(other))

    def ge(self, other: Expr | LiteralValue) -> Compare:
        """Returns an expression that is true where this is at least ``other``."""
        return Compare(CompareOp.GE, self, _as_expr(other))

    def is_in(self, values: Iterable[LiteralValue]) -> IsIn:
        """Returns an expression that is true where this equals one of ``values``.

        Args:
            values: The allowed values. They cannot be None; use
                :meth:`is_null` to test for nulls.

        Raises:
            TypeError: If ``values`` is a single string rather than a
                collection, or contains an unsupported type.
            ValueError: If ``values`` contains None or NaN.
        """
        if isinstance(values, str | bytes):
            raise TypeError("is_in expects a collection of values, not a string")
        return IsIn(self, tuple(Lit(value) for value in values))

    def between(self, low: LiteralValue, high: LiteralValue) -> Between:
        """Returns an expression that is true where ``low <= self <= high``.

        Raises:
            ValueError: If ``low`` is greater than ``high``.
        """
        return Between(self, Lit(low), Lit(high))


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


@dataclass(frozen=True, slots=True, eq=False)
class Lit(Expr):
    """A literal value.

    Two literals are equal only if their values have the same type, so
    ``lit(1)`` and ``lit(True)`` stay distinct even though ``1 == True`` in
    Python.

    Attributes:
        value: A bool, int, float, Decimal, str, date, datetime, time, or
            timedelta. None and NaN are not allowed.
    """

    value: LiteralValue

    def __post_init__(self) -> None:
        """Validates the value.

        Raises:
            TypeError: If the value's type is not supported.
            ValueError: If the value is None, NaN, or a non-finite Decimal.
        """
        value = self.value
        if value is None:
            raise ValueError(
                "a literal cannot be None; use is_null() to test for nulls"
            )
        if not isinstance(value, _LITERAL_TYPES):
            raise TypeError(f"unsupported literal type {type(value).__name__}")
        if isinstance(value, float) and value != value:
            raise ValueError("a literal cannot be NaN")
        if isinstance(value, Decimal) and not value.is_finite():
            raise ValueError("a Decimal literal must be finite")

    def __eq__(self, other: object) -> bool:
        """Compares by value and by the value's type."""
        if not isinstance(other, Lit):
            return NotImplemented
        return type(self.value) is type(other.value) and self.value == other.value

    def __hash__(self) -> int:
        """Hashes consistently with :meth:`__eq__`."""
        return hash((type(self.value), self.value))

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"lit({_literal(self.value)})"


class CompareOp(StrEnum):
    """A comparison operator, named after its builder method."""

    EQ = "eq"
    NE = "ne"
    LT = "lt"
    LE = "le"
    GT = "gt"
    GE = "ge"


@dataclass(frozen=True, slots=True)
class Compare(Expr):
    """Compares two expressions; null if either operand is null.

    Attributes:
        op: The comparison operator.
        left: The left operand.
        right: The right operand.
    """

    op: CompareOp
    left: Expr
    right: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.left)}.{self.op}({_argument(self.right)})"


@dataclass(frozen=True, slots=True)
class IsIn(Expr):
    """True where the operand equals one of the values; null where it is null.

    Attributes:
        operand: The expression to test.
        values: The allowed values. May be empty.
    """

    operand: Expr
    values: tuple[Lit, ...]

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        values = ", ".join(_argument(value) for value in self.values)
        return f"{_receiver(self.operand)}.is_in([{values}])"


@dataclass(frozen=True, slots=True)
class Between(Expr):
    """True where ``low <= operand <= high``; null where the operand is null.

    Attributes:
        operand: The expression to test.
        low: The inclusive lower bound.
        high: The inclusive upper bound.
    """

    operand: Expr
    low: Lit
    high: Lit

    def __post_init__(self) -> None:
        """Rejects reversed bounds.

        Bounds that Python cannot compare are left to the type rules.

        Raises:
            ValueError: If ``low`` is greater than ``high``.
        """
        try:
            reversed_bounds = self.low.value > self.high.value  # type: ignore[operator]
        except TypeError:
            return
        if reversed_bounds:
            low, high = _argument(self.low), _argument(self.high)
            raise ValueError(
                f"between bounds are reversed: {low} is greater than {high}"
            )

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        low, high = _argument(self.low), _argument(self.high)
        return f"{_receiver(self.operand)}.between({low}, {high})"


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


def _argument(node: Node) -> str:
    """Renders a method argument; literals appear as plain Python values."""
    return _literal(node.value) if isinstance(node, Lit) else str(node)


def _literal(value: LiteralValue) -> str:
    if isinstance(value, float) and value in (float("inf"), float("-inf")):
        return f"float({str(value)!r})"
    return repr(value)


def _as_expr(value: Expr | LiteralValue) -> Expr:
    if isinstance(value, Expr):
        return value
    if isinstance(value, Node):
        raise TypeError(f"cannot compare a row expression with {value}")
    return Lit(value)


def lit(value: LiteralValue) -> Lit:
    """Returns a literal. Builder methods wrap plain values automatically.

    Raises:
        TypeError: If the value's type is not supported.
        ValueError: If the value is None, NaN, or a non-finite Decimal.
    """
    return Lit(value)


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
