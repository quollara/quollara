"""Expressions that rules use to say what to compute, on any runtime.

Build them with ``col``, ``lit``, and the methods of ``Expr``,
such as ``col("amount").gt(0)``. A row expression (``Expr``) has a
value for each row; an aggregation (``Agg``) reduces a dataset to one
value. Quollara defines what each one means, and runtimes compute exactly
that:

- A missing value makes an expression missing, except that
  ``false & missing`` is false, ``true | missing`` is true, and
  ``count_where`` counts only the rows where its condition is true.
- NaN equals NaN, and is greater than every other number.
- Integers and decimals are exact. Float32 values are widened to Float64,
  and float arithmetic follows IEEE 754 binary64. Comparisons are exact,
  with the NaN ordering above: ``0.1 + 0.2`` is not ``0.3`` anywhere. Only
  a mean is approximate, as ``Mean`` states.
- A pattern matches anywhere unless anchored with ``^`` and ``$``, which
  mean the start and end of the whole string, and uses only constructs
  every regex engine reads the same way.
- An expression can fail on a row: an ``add`` whose sum does not
  fit Int64, or text that is not a valid value of the type
  ``parse`` reads it as, such as a file's column read as text
  with a declared type. A failure passes through every operator that reads it,
  including ``&`` and ``|``: it is never decided from the other side.
  ``fails`` says where an expression fails. A check leaves the rows on
  which one of its expressions fails out of its other aggregations, and
  counts them as invalid (``count_invalid``); an aggregation asked to
  read such a row fails as a whole.

Nodes are immutable and compare by value. ``str(node)`` shows the builder
code that creates a node.
"""

from __future__ import annotations

import dataclasses
import math
import sys
import typing
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, NoReturn

import pyarrow as pa

from quollara.core import _patterns, date_formats, parse

REVISION = 1
"""Semantic revision of the IR; change only when declarations change meaning."""

type LiteralValue = (
    bool | int | float | Decimal | str | date | datetime | time | timedelta
)
"""Python values that can appear as literals in expressions."""

_LITERAL_TYPES = (bool, int, float, Decimal, str, date, time, timedelta)

# The names conditions and custom rules use; the rest serve runtimes.
__all__ = [
    "Agg",
    "Expr",
    "col",
    "count",
    "count_invalid",
    "count_true",
    "count_where",
    "fails",
    "is_duplicated",
    "lit",
    "maximum",
    "mean",
    "minimum",
    "n_unique",
    "row_count",
]


@dataclass(frozen=True, slots=True)
class Node:
    """Base class of every IR node."""

    def __bool__(self) -> NoReturn:
        """Refuses ``and``, ``or``, ``not``, and ``if``: use ``&``, ``|``, and ``~``.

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
        """Tests whether the value is missing.

        What counts as missing besides no value, such as a NaN, is the
        suite's ``missing=``, which a run gives every column it reads.
        """
        return IsNull(self)

    def is_not_null(self) -> Not:
        """Tests whether the value is present, as ``is_null()`` decides."""
        return Not(self.is_null())

    def field(self, name: str) -> Field:
        """Selects a named struct field, missing where the parent is missing.

        Names are literal, including dots and punctuation. Chain field and
        list access for deeper structures; no path string is interpreted.

        Args:
            name: Nonempty field name in the operand's declared struct type.

        Returns:
            A field selection, missing where its parent or its value is missing.

        Raises:
            TypeError: If the name is not text.
            ValueError: If the name is empty.
        """
        return Field(self, name)

    def list_len(self) -> ListLen:
        """Returns the list length as Int64: zero when empty, missing when missing.

        Returns:
            A length expression; missing items still count toward the length.
        """
        return ListLen(self)

    def list_get(self, index: int) -> ListGet:
        """Selects a list element; missing or out-of-range values give a missing value.

        Args:
            index: Zero-based signed Int64 offset; negatives count from the end.

        Returns:
            An element selection retaining the exact declared element type.

        Raises:
            TypeError: If the index is not an int, or is a bool.
            ValueError: If the index cannot fit signed Int64.
        """
        return ListGet(self, index)

    def list_all(self, predicate: Callable[[Expr], Expr]) -> ListAll:
        """Tests whether every element satisfies a portable predicate.

        The callback builds the condition once; it does not run on data. Empty lists are
        true, missing lists are unknown. False defeats unknown element results;
        otherwise any unknown makes the result unknown. Every element is
        evaluated, including checked arithmetic, even after a false result.

        Args:
            predicate: Builds a Boolean expression using its bound element.
                Nested predicates may also reference outer elements and columns.

        Returns:
            One Boolean, or missing, per parent row.

        Raises:
            TypeError: If the callback does not return an expression.
        """
        return ListAll(self, _bind_predicate(predicate))

    def list_any(self, predicate: Callable[[Expr], Expr]) -> ListAny:
        """Tests whether any element satisfies a portable predicate.

        Empty lists are false, missing lists are unknown. True defeats unknown
        element results; otherwise any unknown makes the result unknown.
        All actual elements are evaluated, including checked arithmetic.

        Args:
            predicate: Called once to build the condition from its bound element.

        Returns:
            One Boolean, or missing, per parent row.

        Raises:
            TypeError: If the callback does not return an expression.
        """
        return ListAny(self, _bind_predicate(predicate))

    def eq(self, other: Expr | LiteralValue) -> Compare:
        """Returns an expression that is true where this equals ``other``."""
        return Compare(CompareOp.EQ, self, _as_expr(other))

    def ne(self, other: Expr | LiteralValue) -> Compare:
        """Returns an expression that is true where this differs from ``other``."""
        return Compare(CompareOp.NE, self, _as_expr(other))

    def near(
        self, other: Expr | LiteralValue, *, within: int | float | None = None
    ) -> Near:
        """Returns whether values are equal up to float rounding, and ``within``.

        Floats are equal where they differ by no more than storing and
        adding them can cause, plus ``within``; equal values also match,
        including NaN with NaN and infinities of the same sign. Without
        ``within``, integers and decimals compare exactly, as ``eq``. A
        missing operand makes the result missing.

        Example:
            ```python
            (col("item_kg") + col("box_kg")).near(col("shipped_kg"))
            col("total").near(col("expected"), within=0.005)
            ```

        Args:
            other: A numeric expression, or a numeric literal read in the
                other operand's type by the type rules.
            within: An inclusive, finite, nonnegative tolerance added to
                float rounding, read as Float64; for floats only, since
                integers and decimals are exact.

        Raises:
            TypeError: If ``within`` is not an int or float, or is a bool.
            ValueError: If ``within`` is negative or cannot be represented
                as a finite Float64.
        """
        return Near(self, _as_expr(other), within)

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
                ``is_null`` to test for missing values.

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

    def matches(self, pattern: str) -> RegexMatch:
        r"""Returns an expression that is true where ``pattern`` matches.

        Write explicit character sets, such as ``[0-9]`` for ASCII digits.
        Constructs that engines interpret differently, such as ``\d``, the
        flags ``i`` and ``x``, and ``{,n}``, are refused, and the error says
        what to write instead. The allowed flags are ``m`` and ``s``.

        Args:
            pattern: A regular expression in the portable subset. It matches
                anywhere in the string unless anchored with ``^`` and ``$``.

        Raises:
            ValueError: If the pattern is invalid or not portable.
        """
        return RegexMatch(self, pattern)

    def str_len(self) -> StrLen:
        """Returns the length of a string in Unicode code points."""
        return StrLen(self)

    def is_valid_date(self, *, format: str = "%Y-%m-%d") -> IsValidDate:
        """Returns an expression that is true where text is a date in a format.

        Example:
            ```python
            col("order_date").is_valid_date(format="%d/%m/%Y")
            ```

        Args:
            format: Fixed-width directives (``%Y``, ``%m``, ``%d``, ``%H``,
                ``%M``, ``%S``) and literal letters, spaces and
                ``- / . : , _``; ``%Y-%m-%d`` by default. See
                ``quollara.core.date_formats``.

        Returns:
            True for a date written in the format, false for any other text,
            including text with spaces around a date, and missing where the
            text is missing.

        Raises:
            ValueError: If the format is not supported.
        """
        return IsValidDate(self, format)

    def parse(self, data_type: pa.DataType, *, exact: bool = False) -> Parse:
        """Reads text as a type, by the rules ``quollara.core.parse`` states.

        A source that reads a file's column as text and declares its type
        reads it through this, so every runtime reads it the same way.

        Example:
            ```python
            ir.col("quantity").parse(pa.int64()).between(1, 100)
            ```

        Args:
            data_type: The type to read the text as, such as ``pa.int64()``.
            exact: For a float type, whether a value the float would change
                fails, instead of being rounded.

        Returns:
            The value of that type; missing where the text is missing. It
            fails on a row where the text is not a valid value.

        Raises:
            TypeError: If text cannot be read as the type.
        """
        return Parse(self, data_type, exact)

    def add(self, other: Expr | LiteralValue) -> Add:
        """Adds numeric row values with the portable semantics of ``Add``.

        Args:
            other: A numeric expression or literal of the same numeric family.

        Returns:
            An addition expression, missing if either operand is missing.
        """
        return Add(self, _as_expr(other))

    def __add__(self, other: Expr | LiteralValue) -> Add:
        """Returns ``self.add(other)``, written ``a + b``."""
        return self.add(other)

    def __radd__(self, other: LiteralValue) -> Add:
        """Returns ``lit(other).add(self)``, written ``value + expression``."""
        return Add(_as_expr(other), self)

    def sub(self, other: Expr | LiteralValue) -> Sub:
        """Subtracts numeric row values with the portable semantics of ``Sub``.

        Args:
            other: A numeric expression or literal.

        Returns:
            A subtraction expression, missing if either operand is missing.
        """
        return Sub(self, _as_expr(other))

    def __sub__(self, other: Expr | LiteralValue) -> Sub:
        """Returns ``self.sub(other)``, written ``a - b``."""
        return self.sub(other)

    def __rsub__(self, other: LiteralValue) -> Sub:
        """Returns ``lit(other).sub(self)``, written ``value - expression``."""
        return Sub(_as_expr(other), self)

    def mul(self, other: Expr | LiteralValue) -> Mul:
        """Multiplies numeric row values with the portable semantics of ``Mul``.

        Example:
            ```python
            (ir.col("quantity") * ir.col("price")).near(ir.col("value"), within=0.005)
            ```

        Args:
            other: A numeric expression or literal.

        Returns:
            A multiplication expression, missing if either operand is missing.
        """
        return Mul(self, _as_expr(other))

    def __mul__(self, other: Expr | LiteralValue) -> Mul:
        """Returns ``self.mul(other)``, written ``a * b``."""
        return self.mul(other)

    def __rmul__(self, other: LiteralValue) -> Mul:
        """Returns ``lit(other).mul(self)``, written ``value * expression``."""
        return Mul(_as_expr(other), self)

    def div(self, other: Expr | LiteralValue) -> Div:
        """Divides numeric row values with the portable semantics of ``Div``.

        Args:
            other: A numeric expression or literal; a row where it is zero fails.

        Returns:
            A division expression, missing if either operand is missing.
        """
        return Div(self, _as_expr(other))

    def __truediv__(self, other: Expr | LiteralValue) -> Div:
        """Returns ``self.div(other)``, written ``a / b``."""
        return self.div(other)

    def __rtruediv__(self, other: LiteralValue) -> Div:
        """Returns ``lit(other).div(self)``, written ``value / expression``."""
        return Div(_as_expr(other), self)

    def neg(self) -> Neg:
        """Negates a numeric row value with the portable semantics of ``Neg``."""
        return Neg(self)

    def __neg__(self) -> Neg:
        """Returns ``self.neg()``, written ``-a``."""
        return self.neg()

    def abs(self) -> Abs:
        """The absolute value, with the portable semantics of ``Abs``."""
        return Abs(self)

    def __abs__(self) -> Abs:
        """Returns ``self.abs()``, written ``abs(a)``."""
        return self.abs()


@dataclass(frozen=True, slots=True)
class Markers:
    """What counts as missing in one column, besides no value.

    A run gives each column reference its column's markers (``marked``),
    so every check, condition and calculation sees a marker as missing.

    Attributes:
        nan: Whether a floating-point NaN is missing; in float columns only.
        empty: Whether empty text, ``""``, is missing; in text columns only.
        values: Values that are missing. Each must be a value the column's
            type can hold exactly, except text in a column read from text,
            such as a CSV's typed column, which is compared with the text
            before it is read as its type.
    """

    nan: bool = False
    empty: bool = False
    values: tuple[LiteralValue, ...] = ()

    def __post_init__(self) -> None:
        """Validates the markers.

        Raises:
            TypeError: If a kind is not a boolean, or a value is not a
                literal, or is a float NaN, which ``nan`` says.
        """
        if not isinstance(self.nan, bool) or not isinstance(self.empty, bool):
            raise TypeError("nan and empty are booleans")
        values = tuple(self.values)
        for value in values:
            if not isinstance(value, _LITERAL_TYPES):
                raise TypeError(
                    f"a marker is a literal value, got {type(value).__name__}"
                )
            if isinstance(value, float) and math.isnan(value):
                raise TypeError("a NaN is a kind of value, not a marker: use nan=True")
        object.__setattr__(self, "values", values)

    @property
    def any(self) -> bool:
        """True if anything besides no value is missing."""
        return self.nan or self.empty or bool(self.values)


@dataclass(frozen=True, slots=True)
class Col(Expr):
    """A reference to a column by name.

    Attributes:
        name: The column name, exactly as it appears in the dataset. Any
            non-empty string is allowed, including spaces and punctuation.
        missing: What else counts as missing in the column, given by the run;
            None when nothing else does.
    """

    name: str
    missing: Markers | None = dataclass_field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        """Validates the column name.

        Raises:
            ValueError: If the name is empty.
            TypeError: If ``missing`` is not ``Markers``.
        """
        if not self.name:
            raise ValueError("column name must be a non-empty string")
        if self.missing is not None and not isinstance(self.missing, Markers):
            raise TypeError("a column's missing values are Markers")

    def __repr__(self) -> str:
        """Shows the markers only when the column has some."""
        markers = "" if self.missing is None else f", missing={self.missing!r}"
        return f"Col(name={self.name!r}{markers})"

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"col({self.name!r})"


@dataclass(frozen=True, slots=True)
class Field(Expr):
    """A declared struct field, null where its parent or its value is null.

    Attributes:
        operand: Struct-valued expression, including another navigation node.
        name: Exact field name; dots have no special meaning.
    """

    operand: Expr
    name: str

    def __post_init__(self) -> None:
        """Validates the operand and field name.

        Raises:
            TypeError: If the operand is not an expression or name is not text.
            ValueError: If the field name is empty.
        """
        _expression(self.operand, "field")
        if not isinstance(self.name, str):
            raise TypeError("field name must be a string")
        if not self.name:
            raise ValueError("field name must be non-empty")

    def __str__(self) -> str:
        """Renders builder code that rebuilds this selection."""
        return f"{_receiver(self.operand)}.field({self.name!r})"


@dataclass(frozen=True, slots=True)
class ListLen(Expr):
    """The Int64 length of a list; null for missing, zero for empty.

    Attributes:
        operand: List-valued expression; null elements still count.
    """

    operand: Expr

    def __post_init__(self) -> None:
        """Validates that the operand is an expression.

        Raises:
            TypeError: If the operand is not an expression.
        """
        _expression(self.operand, "list_len")

    def __str__(self) -> str:
        """Renders builder code that rebuilds this length."""
        return f"{_receiver(self.operand)}.list_len()"


@dataclass(frozen=True, slots=True)
class ListGet(Expr):
    """One list element, null for missing lists or out-of-range offsets.

    Negative indices count backward from the end: -1 selects the last item.
    The result retains the element's exact type, including nested containers.

    Attributes:
        operand: List-valued expression.
        index: Signed Int64 offset, zero-based when nonnegative.
    """

    operand: Expr
    index: int

    def __post_init__(self) -> None:
        """Validates the operand and portable index.

        Raises:
            TypeError: If the operand is not an expression or index is not an int.
            ValueError: If the index cannot fit signed Int64.
        """
        _expression(self.operand, "list_get")
        if not isinstance(self.index, int) or isinstance(self.index, bool):
            raise TypeError("list_get index must be an integer")
        if not -(2**63) <= self.index < 2**63:
            raise ValueError("list_get index must fit signed Int64")

    def __str__(self) -> str:
        """Renders builder code that rebuilds this selection."""
        return f"{_receiver(self.operand)}.list_get({self.index})"


@dataclass(frozen=True, slots=True)
class Element(Expr):
    """A lexically bound list element, never a dataset column.

    Attributes:
        depth: Zero for the nearest enclosing predicate, one for its parent.
        binding: Temporary builder identity, removed when its callback closes.
            Completed IR always has None here; escaped builder values fail
            validation. Use list_all/list_any callbacks to create bindings.
    """

    depth: int = 0
    binding: object | None = dataclass_field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Rejects invalid lexical depths."""
        if not isinstance(self.depth, int) or isinstance(self.depth, bool):
            raise TypeError("element depth must be an integer")
        if self.depth < 0:
            raise ValueError("element depth must be nonnegative")

    def __str__(self) -> str:
        """Renders a diagnostic name outside its enclosing predicate."""
        return f"Element({self.depth})"


@dataclass(frozen=True, slots=True)
class ListAll(Expr):
    """Kleene conjunction of a predicate over every actual list element.

    Empty lists yield true; missing lists yield null. The predicate is Boolean
    and scoped to its element. Dataset window operations inside it are invalid.
    """

    operand: Expr
    predicate: Expr

    def __post_init__(self) -> None:
        """Validates expression operands; element types are checked later."""
        _expression(self.operand, "list_all")
        _expression(self.predicate, "list_all")

    def __str__(self) -> str:
        """Renders reusable lambda builder code."""
        return _quantifier_text(self, ())


@dataclass(frozen=True, slots=True)
class ListAny(Expr):
    """Kleene disjunction of a predicate over every actual list element.

    Empty lists yield false; missing lists yield null. Every element is
    evaluated, so a true result never hides arithmetic errors elsewhere.
    """

    operand: Expr
    predicate: Expr

    def __post_init__(self) -> None:
        """Validates expression operands; element types are checked later."""
        _expression(self.operand, "list_any")
        _expression(self.predicate, "list_any")

    def __str__(self) -> str:
        """Renders reusable lambda builder code."""
        return _quantifier_text(self, ())


def _bind_predicate(predicate: Callable[[Expr], Expr]) -> Expr:
    token = object()
    result = _expression(predicate(Element(binding=token)), "list predicate")

    def bind(node: Node, depth: int = 0) -> Node:
        if isinstance(node, Element) and node.binding is token:
            return Element(depth)
        if isinstance(node, (ListAll, ListAny)):
            return dataclasses.replace(
                node,
                operand=typing.cast(Expr, bind(node.operand, depth)),
                predicate=typing.cast(Expr, bind(node.predicate, depth + 1)),
            )
        return rebuild(node, lambda child: bind(child, depth))

    return typing.cast(Expr, bind(result))


def _quantifier_text(node: ListAll | ListAny, names: tuple[str, ...]) -> str:
    # Local only: a rendering aid, not a new IR node or supported operation.
    @dataclass(frozen=True, slots=True)
    class Rendered(Expr):
        text: str

        def __str__(self) -> str:
            return self.text

    def render(child: Node, bound: tuple[str, ...]) -> Node:
        if isinstance(child, Element):
            return Rendered(
                bound[child.depth] if child.depth < len(bound) else str(child)
            )
        if isinstance(child, (ListAll, ListAny)):
            return Rendered(_quantifier_text(child, bound))
        return rebuild(child, lambda value: render(value, bound))

    name = f"item{len(names)}"
    operand = render(node.operand, names)
    body = render(node.predicate, (name, *names))
    method = "list_all" if isinstance(node, ListAll) else "list_any"
    return f"{_receiver(typing.cast(Expr, operand))}.{method}(lambda {name}: {body})"


@dataclass(frozen=True, slots=True)
class IsNull(Expr):
    """Tests whether the operand is missing. The result is always boolean.

    Attributes:
        operand: The expression to test.
        nan_is_missing: Whether a floating-point NaN also counts as missing.
            Quollara sets it where it needs one, such as to tell a NaN apart;
            a suite's ``missing=`` decides it for the checks.
    """

    operand: Expr
    nan_is_missing: bool = dataclass_field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        """Raises TypeError if the policy is not a boolean."""
        if not isinstance(self.nan_is_missing, bool):
            raise TypeError("nan_is_missing must be a bool")

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return self._call("is_null")

    def _call(self, method: str) -> str:
        option = "nan_is_missing=True" if self.nan_is_missing else ""
        return f"{_receiver(self.operand)}.{method}({option})"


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
            return self.operand._call("is_not_null")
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
        """Hashes consistently with ``__eq__``."""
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
    """Compares two expressions; missing if either operand is missing.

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
class Near(Expr):
    """Compares floating values up to float rounding, and an optional tolerance.

    True if the operands compare equal, including NaN with NaN and an
    infinity with itself. Otherwise true where every value it adds is
    finite and the difference is at most the tolerance plus what float
    rounding can cause. Null if either operand is null. In Float64, after
    widening Float32 values, it is exactly:

    ```text
    sizes = ((|r[0]| + |r[1]|) + ...) + |r[n-1]|
    near  = sizes <= MAX_FLOAT64
            and |left - right| <= within + sizes * (k * unit_roundoff)
    ```

    where ``r`` are the values in ``rounding``, in order, ``n`` how many
    there are, and ``k`` is ``n + steps``. Every runtime computes these
    steps in this order, so all of them decide every row alike, the
    boundary included.

    Type checking fills in ``rounding``, ``steps`` and
    ``unit_roundoff``. The rounding values are the terms ``left`` and
    ``right`` add or subtract, each as its size: a value itself, and a
    product or quotient as the product or quotient of its operands' sizes,
    where a sum's size is the sum of its terms' sizes. ``steps`` counts the
    roundings that products and quotients add, and the unit is that of
    the float type (``2**-53``, or ``2**-24`` where a value is Float32).
    That allows a little more than the most that storing those values and
    computing with them can move the two sides apart. Written by a user,
    all three are left out, and the node means only its tolerance. Without
    ``within``, integers and decimals compare exactly, as ``eq``.

    Attributes:
        left: The left numeric operand.
        right: The right numeric operand.
        within: A finite, nonnegative tolerance added to float rounding,
            interpreted as Float64; None for float rounding alone. Floats
            only: integers and decimals are exact.
        rounding: The values whose sizes bound the rounding, in order.
        unit_roundoff: The rounding unit those values are stored with.
        steps: The roundings that products and quotients add.
    """

    left: Expr
    right: Expr
    within: int | float | None = None
    rounding: tuple[Expr, ...] = ()
    unit_roundoff: float = 0.0
    steps: int = 0

    def __post_init__(self) -> None:
        """Checks the tolerance and the rounding unit.

        Raises:
            TypeError: If the tolerance is not an int or float, or is a bool.
            ValueError: If the tolerance is negative or cannot be represented
                as a finite Float64, or the rounding unit is not 0, 2**-53
                or 2**-24.
        """
        if self.within is not None:
            message = "near within must be a finite, nonnegative int or float"
            if isinstance(self.within, bool) or not isinstance(
                self.within, int | float
            ):
                raise TypeError(
                    "near within must be an int or float, not "
                    f"{type(self.within).__name__}"
                )
            try:
                finite = math.isfinite(self.within)
            except OverflowError:
                finite = False
            if not finite or self.within < 0:
                raise ValueError(message)
        if self.unit_roundoff not in (0.0, FLOAT64_ROUNDOFF, FLOAT32_ROUNDOFF):
            raise ValueError("near unit_roundoff must be 0, 2**-53 or 2**-24")
        if isinstance(self.steps, bool) or not isinstance(self.steps, int):
            raise TypeError("near steps must be an int")
        if self.steps < 0:
            raise ValueError("near steps must be nonnegative")

    @property
    def tolerance(self) -> float:
        """The tolerance, as Float64: 0 without ``within``."""
        return 0.0 if self.within is None else float(self.within)

    @property
    def factor(self) -> float:
        """``k * unit_roundoff``, which the sizes are multiplied by; exact."""
        return (len(self.rounding) + self.steps) * self.unit_roundoff

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        within = "" if self.within is None else f", within={self.within!r}"
        return f"{_receiver(self.left)}.near({_argument(self.right)}{within})"


FLOAT64_ROUNDOFF = 2.0**-53
"""Float64's rounding unit: storing or adding moves a value by at most this share."""

FLOAT32_ROUNDOFF = 2.0**-24
"""The rounding unit of Float32."""

MAX_FLOAT64 = sys.float_info.max
"""The largest finite Float64, which a finite sum of sizes cannot exceed."""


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
        """Rejects bounds that are reversed as written.

        Bounds of one type, and numbers of any kind, such as ``2`` and
        ``1.5``, compare as written (see ``written_order``). Other bounds of
        different types are ordered by the type rules, once both are read as
        values of the operand's type.

        Raises:
            ValueError: If ``low`` is greater than ``high``.
        """
        if not (isinstance(self.low, Lit) and isinstance(self.high, Lit)):
            return  # validate() names a bound that is not a literal
        if bounds_reversed(self.low, self.high):
            low, high = _argument(self.low), _argument(self.high)
            raise ValueError(
                f"between bounds are reversed: {low} is greater than {high}"
            )

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        low, high = _argument(self.low), _argument(self.high)
        return f"{_receiver(self.operand)}.between({low}, {high})"


@dataclass(frozen=True, slots=True)
class RegexMatch(Expr):
    """True where the pattern matches the string; null where it is null.

    Attributes:
        operand: A string expression.
        pattern: A regular expression in the portable subset.
    """

    operand: Expr
    pattern: str

    def __post_init__(self) -> None:
        """Checks that the pattern is valid and portable.

        Raises:
            ValueError: If the pattern is invalid or uses a construct that
                regex engines interpret differently.
        """
        _patterns.check(self.pattern)

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.operand)}.matches({self.pattern!r})"


@dataclass(frozen=True, slots=True)
class StrLen(Expr):
    """The length of a string in Unicode code points; null where it is null.

    Attributes:
        operand: A string expression.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.operand)}.str_len()"


@dataclass(frozen=True, slots=True)
class IsValidDate(Expr):
    """Whether text is a date written in a format; null where it is null.

    True where the text has the format's exact shape, each part is in its
    range, and a day is a real day of its month, as
    ``quollara.core.date_formats`` defines; false for any other text,
    including text with spaces around a date, non-ASCII digits, and year
    0000.

    Attributes:
        operand: A string expression whose original value remains unchanged.
        format: The format, of fixed-width directives such as ``%d/%m/%Y``;
            one that is not supported is refused when constructed.
    """

    operand: Expr
    format: str = "%Y-%m-%d"

    def __post_init__(self) -> None:
        """Reads the format.

        Raises:
            TypeError: If ``format`` is not text.
            ValueError: If ``format`` is not a supported date format.
        """
        date_formats.layout(self.format)

    @property
    def layout(self) -> date_formats.Layout:
        """Where each part of the format is, and the text a value must match."""
        return date_formats.layout(self.format)

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.operand)}.is_valid_date(format={self.format!r})"


@dataclass(frozen=True, slots=True)
class Add(Expr):
    """Adds two numbers; missing if either operand is missing.

    The rules every arithmetic node shares, which every runtime follows:

    - Signed integers of up to 64 bits widen to Int64. An exact result that
      does not fit Int64 fails the row: never a wrapped or missing value.
    - Float32 and Float64 widen to Float64 and follow IEEE 754 (including
      NaN, infinities and overflow to infinity).
    - An integer with a float is converted to Float64. That is exact for
      integers of magnitude at most ``2**53``; a larger one fails the row.
    - An integer with a decimal is read as a decimal of scale 0, exactly.
    - A decimal with a float, unsigned integers, and other number types are
      refused before the run, rather than losing exactness.
    - Integer literals must fit Int64; a decimal literal's precision and
      scale follow its exact value and written scale.
    - Untyped nulls adopt the other operand's type; two use Int64.

    Decimal128 sums need the same nonnegative scale on both sides (an
    integer takes the other side's scale). The result has that scale and
    precision ``max(left.precision, right.precision) + 1``; above 38 it is
    refused before the run. Decimal arithmetic is exact, with no rounding.

    Attributes:
        left: The left numeric expression.
        right: The right numeric expression.
    """

    left: Expr
    right: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.left)}.add({_argument(self.right)})"


@dataclass(frozen=True, slots=True)
class Sub(Expr):
    """Subtracts ``right`` from ``left``; missing if either operand is missing.

    It follows ``Add``'s rules, decimals included: the same scale on
    both sides, and precision ``max(left.precision, right.precision) + 1``.

    Attributes:
        left: The numeric expression subtracted from.
        right: The numeric expression subtracted.
    """

    left: Expr
    right: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.left)}.sub({_argument(self.right)})"


@dataclass(frozen=True, slots=True)
class Mul(Expr):
    """Multiplies two numbers; missing if either operand is missing.

    It follows ``Add``'s rules for integers, floats and conversions.
    Decimals of any nonnegative scales multiply exactly: the result has
    scale ``left.scale + right.scale`` and precision
    ``left.precision + right.precision + 1``; above 38 it is refused before
    the run.

    Attributes:
        left: The left numeric expression.
        right: The right numeric expression.
    """

    left: Expr
    right: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.left)}.mul({_argument(self.right)})"


@dataclass(frozen=True, slots=True)
class Div(Expr):
    """Divides ``left`` by ``right``, in Float64; null if either is null.

    Integers and floats divide as Float64, with IEEE 754 rounding; an
    integer converts as ``Add`` states. A row whose divisor is zero
    fails, so a quotient is never silently infinite or NaN from a zero
    divisor. Decimals are refused before the run: engines disagree on a
    decimal quotient's scale, so no portable result exists yet.

    Attributes:
        left: The dividend, a numeric expression.
        right: The divisor, a numeric expression.
    """

    left: Expr
    right: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.left)}.div({_argument(self.right)})"


@dataclass(frozen=True, slots=True)
class Neg(Expr):
    """The negation of a number; null if the operand is null.

    Integers widen to Int64; ``-2**63``, which has no Int64 negation, fails
    the row. Floats widen to Float64; decimals keep their type. Exact.

    Attributes:
        operand: The numeric expression.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.operand)}.neg()"


@dataclass(frozen=True, slots=True)
class Abs(Expr):
    """The absolute value of a number; null if the operand is null.

    Integers widen to Int64; ``-2**63`` fails the row. Floats widen to
    Float64 (NaN stays NaN); decimals keep their type. Exact.

    Attributes:
        operand: The numeric expression.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.operand)}.abs()"


ARITHMETIC = (Add, Sub, Mul, Div, Neg, Abs)
"""The arithmetic nodes. Each can fail on a row, as ``Add`` states."""


@dataclass(frozen=True, slots=True)
class Parse(Expr):
    """Text read as a type; missing where the text is missing.

    It fails on a row where the text is not a valid value of the type, by
    the rules ``quollara.core.parse`` states, which every runtime
    follows.

    Attributes:
        operand: A string expression.
        data_type: The type the text is read as.
        exact: For a float type, whether a value the float would change
            fails.
    """

    operand: Expr
    data_type: pa.DataType
    exact: bool = False

    def __post_init__(self) -> None:
        """Validates the type.

        Raises:
            TypeError: If text cannot be read as the type.
        """
        if not isinstance(self.data_type, pa.DataType) or not parse.can_parse(
            self.data_type
        ):
            raise TypeError(f"parse cannot read text as {self.data_type!r}")

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        exact = ", exact=True" if self.exact else ""
        return (
            f"{_receiver(self.operand)}.parse(pa.{_arrow_code(self.data_type)}{exact})"
        )


def _arrow_code(data_type: pa.DataType) -> str:
    # The builder code of the common types; others by their Arrow name.
    if pa.types.is_timestamp(data_type):
        zone = f", tz={data_type.tz!r}" if data_type.tz else ""
        return f"timestamp({data_type.unit!r}{zone})"
    if pa.types.is_time32(data_type) or pa.types.is_time64(data_type):
        return f"{data_type}".replace("[", "('").replace("]", "')")
    if pa.types.is_decimal(data_type):
        return f"decimal128({data_type.precision}, {data_type.scale})"
    names = {
        "bool": "bool_()",
        "double": "float64()",
        "float": "float32()",
        "date32[day]": "date32()",
    }
    return names.get(str(data_type), f"{data_type}()")


@dataclass(frozen=True, slots=True)
class Fails(Expr):
    """True where evaluating any operand fails on the row; false otherwise.

    An expression fails on a row where an ``add`` in it, wherever it is
    nested, does not fit Int64 on that row, or where it reads text that is
    not a valid value (``Parse``). ``fails`` is never null, and never
    fails itself. With no operand that can fail, it is false.

    Attributes:
        operands: The expressions to evaluate; at least one.
    """

    operands: tuple[Expr, ...]

    def __post_init__(self) -> None:
        """Requires at least one operand.

        Raises:
            ValueError: If there are no operands.
        """
        if not self.operands:
            raise ValueError("fails needs at least one expression")

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"fails({', '.join(str(o) for o in self.operands)})"


@dataclass(frozen=True, slots=True)
class CountTrue(Expr):
    """Counts true predicates within a row, producing a non-null Int64.

    False and null predicates contribute zero, like ``count_where`` across
    rows. With no predicates the count is zero. Use separate completeness
    checks if null predicates are not acceptable.

    Attributes:
        predicates: Boolean expressions evaluated for the same row.
    """

    predicates: tuple[Expr, ...]

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"count_true({', '.join(str(p) for p in self.predicates)})"


@dataclass(frozen=True, slots=True)
class IsDuplicated(Expr):
    """True where the row's key appears in more than one row.

    The key is the combination of the operands' values. A row with a null in
    any key operand is never a duplicate, so the result is null there:
    missing values are for ``is_null`` checks, not uniqueness checks. NaN
    equals NaN, following the total order.

    Attributes:
        operands: The expressions that form the key; at least one.
    """

    operands: tuple[Expr, ...]

    def __post_init__(self) -> None:
        """Requires at least one operand.

        Raises:
            ValueError: If there are no operands.
        """
        if not self.operands:
            raise ValueError("is_duplicated needs at least one expression")

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"is_duplicated({', '.join(str(o) for o in self.operands)})"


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
        operand: The expression whose values are counted; missing values are not.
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


@dataclass(frozen=True, slots=True)
class CountInvalid(Agg):
    """The number of rows a check applies to that are invalid for it.

    A row is invalid for a check where one of the check's expressions fails
    on it (``Fails``): its metrics, its failing-row condition, or its
    own ``where=``. The check's other aggregations leave these rows out, so
    a rule adds this count to judge them, as rows that did not pass. It
    means something only among a check's metrics; a run computes it, and a
    runtime never does.
    """

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return "count_invalid()"


@dataclass(frozen=True, slots=True)
class NUnique(Agg):
    """The number of distinct non-null values; NaN counts as one value.

    Attributes:
        operand: The expression whose distinct values are counted.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"n_unique({self.operand})"


@dataclass(frozen=True, slots=True)
class Minimum(Agg):
    """The smallest non-null value; null if there is none.

    Attributes:
        operand: An orderable expression.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"minimum({self.operand})"


@dataclass(frozen=True, slots=True)
class Maximum(Agg):
    """The largest non-null value; NaN if any value is NaN.

    Attributes:
        operand: An orderable expression.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"maximum({self.operand})"


@dataclass(frozen=True, slots=True)
class Mean(Agg):
    """The mean of the non-null values, as a float; null if there are none.

    Its value is the exact mean of the stored values, rounded to a float.
    Runs, thread counts, and evaluators may use different orders of
    addition. Each result differs from this value by at most
    ``(n + 4) * 2**-53 * mean(abs(values)) + n * 2**-1074``, where ``n`` is
    the number of non-null values. The last term allows underflow when
    scaling very small values. When large values of opposite sign cancel,
    the allowed error can be all of a small mean.

    Finite values have a finite mean. It is NaN if any value is NaN or the
    values include both infinities, and otherwise the infinity they include.

    Attributes:
        operand: A numeric expression.
    """

    operand: Expr

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"mean({self.operand})"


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
    """Returns an aggregation counting rows where ``operand`` has a value.

    Args:
        operand: The expression whose values are counted; missing values are not.

    Raises:
        TypeError: If ``operand`` is not a Quollara expression.
    """
    return Count(_expression(operand, "count"))


def count_where(predicate: Expr) -> CountWhere:
    """Returns an aggregation counting rows where ``predicate`` is true.

    Args:
        predicate: A boolean expression. Rows where it is missing are not counted.

    Raises:
        TypeError: If ``predicate`` is not a Quollara expression, such as the bool
            that Python's ``==`` returns.
    """
    return CountWhere(_expression(predicate, "count_where"))


def count_invalid() -> CountInvalid:
    """Returns the count of the rows a check applies to that are invalid for it.

    A rule declares it among its metrics to judge those rows, which its
    other metrics leave out, such as in a share's denominator:

    ```python
    def metrics(self):
        c = ir.col(self.column)
        return {
            "rows": ir.row_count(),  # the valid rows
            "failing": ir.count_where(c.is_null()),
            "invalid": ir.count_invalid(),
        }
    ```
    """
    return CountInvalid()


def fails(*operands: Expr) -> Fails:
    """Returns an expression that is true where an operand fails on the row.

    Example:
        ```python
        ir.fails(ir.col("a").add(ir.col("b")))  # where the sum overflows
        ```

    Args:
        *operands: The expressions to evaluate.

    Raises:
        ValueError: If no operands are given.
        TypeError: If an operand is not a Quollara expression.
    """
    return Fails(tuple(_expression(o, "fails") for o in operands))


def can_fail(*nodes: Node, columns: Collection[str] = ()) -> bool:
    """Reports whether an expression can fail on a row, from its nodes alone.

    Args:
        *nodes: The trees to inspect.
        columns: The columns whose values can be invalid, so that reading
            one can fail, such as a file's columns read as text.

    Returns:
        True if a tree holds arithmetic or a ``parse``, or reads one of
        ``columns``, outside ``fails``; most float and decimal
        arithmetic never fails, so this can be true for an expression that
        does not.
    """

    def failing(node: Node) -> bool:
        if isinstance(node, Fails):
            return False
        if isinstance(node, (*ARITHMETIC, Parse)):
            return True
        if isinstance(node, Col) and node.name in columns:
            return True
        for field in dataclasses.fields(node):
            value = getattr(node, field.name)
            for child in value if isinstance(value, tuple) else (value,):
                if isinstance(child, Node) and failing(child):
                    return True
        return False

    return any(failing(node) for node in nodes)


def count_true(*predicates: Expr) -> CountTrue:
    """Counts true predicates across columns within each row.

    Args:
        *predicates: Boolean expressions. False and missing contribute zero;
            no predicates yields zero.

    Returns:
        An Int64 row expression that is never missing, not an aggregation across rows.

    Raises:
        TypeError: If a predicate is not a Quollara expression.
    """
    return CountTrue(tuple(_expression(p, "count_true") for p in predicates))


def is_duplicated(*operands: Expr) -> IsDuplicated:
    """Returns an expression that is true where the operands' key repeats.

    Args:
        *operands: The expressions that form the key.

    Raises:
        ValueError: If no operands are given.
        TypeError: If an operand is not a Quollara expression.
    """
    return IsDuplicated(tuple(_expression(o, "is_duplicated") for o in operands))


def n_unique(operand: Expr) -> NUnique:
    """Returns an aggregation counting distinct values, leaving out missing ones.

    Raises:
        TypeError: If ``operand`` is not a Quollara expression.
    """
    return NUnique(_expression(operand, "n_unique"))


def minimum(operand: Expr) -> Minimum:
    """Returns an aggregation of the smallest value, leaving out missing ones.

    Raises:
        TypeError: If ``operand`` is not a Quollara expression.
    """
    return Minimum(_expression(operand, "minimum"))


def maximum(operand: Expr) -> Maximum:
    """Returns an aggregation of the largest value, leaving out missing ones.

    Raises:
        TypeError: If ``operand`` is not a Quollara expression.
    """
    return Maximum(_expression(operand, "maximum"))


def mean(operand: Expr) -> Mean:
    """Returns an aggregation of the mean of the values, leaving out missing ones.

    Raises:
        TypeError: If ``operand`` is not a Quollara expression.
    """
    return Mean(_expression(operand, "mean"))


def validate(node: object, kind: type[Node] = Node, *, _depth: int = 0) -> None:
    """Checks that a tree holds IR nodes wherever its node types require them.

    A tree built with the builders always does. This catches, for example,
    the bool that Python's ``==`` gives for ``col("status") == "paid"``.

    Args:
        node: The tree to check.
        kind: The kind of node the root must be, such as ``Agg`` for a
            metric or ``Expr`` for a condition.

    Raises:
        TypeError: If the root, or any operand, is not the kind of node its
            place requires. The message names the operand and its parent.
    """
    if not isinstance(node, kind):
        raise TypeError(
            f"{_described(node)} is not {_kind_name(kind)}{_hint(node, kind)}"
        )
    if isinstance(node, Element) and (node.binding is not None or node.depth >= _depth):
        raise TypeError("element is outside its list predicate binding")
    for name, required, many in _operand_fields(type(node)):
        value = getattr(node, name)
        for operand in value if many and isinstance(value, tuple) else (value,):
            if not isinstance(operand, required):
                place = f"one of the {name}" if many else f"the {name}"
                raise TypeError(
                    f"{place} of {node} is {_described(operand)}, not "
                    f"{_kind_name(required)}{_hint(operand, required)}"
                )
            depth = _depth + int(
                isinstance(node, (ListAll, ListAny)) and name == "predicate"
            )
            validate(operand, required, _depth=depth)


type _OperandFields = tuple[tuple[str, type[Node], bool], ...]
_operand_fields_of: dict[type[Node], _OperandFields] = {}


def _operand_fields(node_type: type[Node]) -> _OperandFields:
    """The fields of a node type declared to hold nodes, or tuples of nodes."""
    if node_type not in _operand_fields_of:
        _operand_fields_of[node_type] = _declared_operands(node_type)
    return _operand_fields_of[node_type]


def _declared_operands(node_type: type[Node]) -> _OperandFields:
    hints = typing.get_type_hints(node_type)
    fields: list[tuple[str, type[Node], bool]] = []
    for field in dataclasses.fields(node_type):
        hint = hints.get(field.name)
        many = typing.get_origin(hint) is tuple
        target = typing.get_args(hint)[0] if many and typing.get_args(hint) else hint
        if isinstance(target, type) and issubclass(target, Node):
            fields.append((field.name, target, many))
    return tuple(fields)


def _expression(value: Expr, builder: str) -> Expr:
    if isinstance(value, Expr):
        return value
    hint = _hint(value, Expr)
    raise TypeError(
        f"{builder} expects an IR expression, got {_described(value)}{hint}"
    )


def _described(value: object) -> str:
    if isinstance(value, bool):
        return f"the bool {value}"
    if isinstance(value, Node):
        return str(value)
    name = type(value).__name__
    article = "an" if name[:1].lower() in "aeiou" else "a"
    return f"{value!r} ({article} {name})"


def _kind_name(kind: type[Node]) -> str:
    if issubclass(kind, Agg):
        return "an IR aggregation"
    if issubclass(kind, Lit):
        return "an IR literal"
    if issubclass(kind, Expr):
        return "an IR expression"
    return "an IR node"


def _hint(value: object, kind: type[Node]) -> str:
    # Python's == and != compare nodes as values and return a bool.
    if isinstance(value, bool):
        return "; compare with .eq(), not =="
    # An expression has one value for each row, where one value for all the
    # rows is needed, such as a condition returned as a metric.
    if issubclass(kind, Agg) and isinstance(value, Expr):
        return (
            ": it has one value for each row; aggregate it, such as with "
            "count_where() for a condition or mean() for a number"
        )
    return ""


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


def rebuild[N: Node](node: N, transform: Callable[[Node], Node]) -> N:
    """Returns ``node`` with each of its children replaced by ``transform(child)``.

    Children are found as ``walk`` finds them. The rebuilt node is
    validated again.

    Args:
        node: The node to rebuild.
        transform: Maps each child to its replacement, of the same kind.

    Returns:
        A node of the same type with the transformed children.
    """
    changes: dict[str, object] = {}
    for field in dataclasses.fields(node):
        value = getattr(node, field.name)
        if isinstance(value, Node):
            changes[field.name] = transform(value)
        elif isinstance(value, tuple):
            changes[field.name] = tuple(
                transform(item) if isinstance(item, Node) else item for item in value
            )
    return dataclasses.replace(node, **changes) if changes else node


def written_order(first: object, second: object) -> int | None:
    """Compares two literal values as written.

    Values of one type compare as they are. Numbers of different kinds, an
    integer, a float and a decimal, compare by the number each one writes: a
    float by its shortest form, so ``0.1`` is ``Decimal("0.1")``, as the type
    rules read it in a decimal column. Other values of different types, such
    as a date and a number, are left to the type rules.

    Args:
        first: One literal value.
        second: The other literal value.

    Returns:
        -1, 0 or 1 if ``first`` is less than, equal to or greater than
        ``second``, or None if they do not order with each other as written.
    """
    if type(first) is not type(second):
        if not (_is_number(first) and _is_number(second)):
            return None
        first, second = _written_number(first), _written_number(second)
    try:
        # Literal values order only with their own kind.
        ordered: Any = first
        return -1 if ordered < second else 1 if ordered > second else 0
    except TypeError:
        # Such as a naive and an aware datetime.
        return None


def bounds_reversed(low: Lit, high: Lit) -> bool:
    """Reports whether a lower bound is greater than an upper bound, as written.

    Args:
        low: The lower bound.
        high: The upper bound.

    Returns:
        True if ``low`` is greater than ``high`` by ``written_order``. Values
        that do not order with each other, such as a date and a number, are
        not reversed: the type rules refuse them.
    """
    return written_order(low.value, high.value) == 1


def _is_number(value: object) -> bool:
    """Reports whether a literal value is an integer, a float or a decimal."""
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)


def _written_number(value: object) -> object:
    """Returns a float as the decimal it writes, and other numbers as they are."""
    return Decimal(repr(value)) if isinstance(value, float) else value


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


def marked[N: Node](node: N, markers: Callable[[str], Markers | None]) -> N:
    """Returns ``node`` with each column reference given its column's markers.

    Args:
        node: An expression or aggregation.
        markers: The markers of a column, by name; None for a column whose
            only missing value is no value.

    Returns:
        The tree, each ``Col`` carrying its markers. The original tree is
        never changed.
    """

    def transform(child: Node) -> Node:
        if isinstance(child, Col):
            given = markers(child.name)
            own = child.missing
            if own is not None and given is not None:
                # A rule's own markers, such as numbers without NaN, add to
                # the column's.
                given = Markers(
                    nan=own.nan or given.nan,
                    empty=own.empty or given.empty,
                    values=(*own.values, *given.values),
                )
            elif given is None:
                given = own
            if given is None or not given.any:
                return Col(child.name)
            return Col(child.name, missing=given)
        return rebuild(child, transform)

    return typing.cast(N, transform(node))


def column_markers(*nodes: Node) -> dict[str, Markers]:
    """Returns the markers the column references in ``nodes`` carry, by name."""
    return {
        node.name: node.missing
        for root in nodes
        for node in walk(root)
        if isinstance(node, Col) and node.missing is not None
    }


def slice_of(where: Expr | None) -> dict[str, LiteralValue] | None:
    """Returns the part of the data a condition selects, as column values.

    Read from the declaration alone, never from data, so it is the same on
    every runtime. The values are what was asked for: a row whose value is
    invalid for its type is still read, and invalid for every check.

    Example:
        ```python
        slice_of(col("day").eq(day) & col("region").eq("east"))
        # {"day": day, "region": "east"}
        slice_of(col("day").ge(day))   # None
        ```

    Args:
        where: A condition that selects rows, or None for every row.

    Returns:
        ``{}`` for every row. For ``col(...) == value``, either way round,
        or such equalities joined with ``&``, each column once, the values,
        sorted by column name. Otherwise None: the condition is not values,
        and never partly read as values.
    """
    if where is None:
        return {}
    found: dict[str, LiteralValue] = {}
    pending = [where]
    while pending:
        node = pending.pop()
        match node:
            case And(left, right):
                pending += [right, left]
            case Compare(CompareOp.EQ, Col(name), Lit(value)) | Compare(
                CompareOp.EQ, Lit(value), Col(name)
            ) if name not in found:
                found[name] = value
            case _:
                return None
    return dict(sorted(found.items()))


def referenced_values(*nodes: Node) -> tuple[Expr, ...]:
    """Returns selected value paths, without their intermediate containers.

    Unlike root columns used for loading, these paths identify the values
    whose absence can make a check undecidable. A leaf can be missing while
    its parent struct is present. Repeated paths appear once, in tree order.

    Args:
        *nodes: Trees to inspect.

    Returns:
        Column, field, and element selections used as inputs.
    """

    def inputs(node: Node) -> Iterator[Expr]:
        if isinstance(node, (Col, Field, ListGet, ListAll, ListAny)):
            yield node
            return
        for field in dataclasses.fields(node):
            value = getattr(node, field.name)
            for child in value if isinstance(value, tuple) else (value,):
                if isinstance(child, Node):
                    yield from inputs(child)

    return tuple(dict.fromkeys(value for root in nodes for value in inputs(root)))
