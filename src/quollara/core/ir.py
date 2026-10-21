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

Null semantics follow SQL three-valued (Kleene) logic:

- An operation on a null input yields null.
- ``false & null`` is false, and ``true | null`` is true.
- :class:`CountWhere` counts only rows where the predicate is true; a null
  predicate is not counted.

Numbers are compared in a total order: NaN equals NaN and is greater than
every other number.

Regular expressions match anywhere in a string unless anchored; ``^`` and
``$`` anchor to the start and end of the whole string, and ``.`` does not
match a newline. Patterns are limited to a portable subset that regex engines
interpret the same way, checked when the expression is built.
"""

from __future__ import annotations

import dataclasses
import re
import typing
import warnings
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

    def matches(self, pattern: str) -> RegexMatch:
        r"""Returns an expression that is true where ``pattern`` matches.

        Write explicit character sets, such as ``[0-9]`` for ASCII digits.
        Classes such as ``\d`` and case-insensitive flags are refused because
        engines interpret them differently. The allowed flags are ``m``,
        ``s``, and ``x``. With ``x``, escape whitespace and ``#`` inside
        character classes, and non-ASCII whitespace outside them.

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
        """Tests a string's calendar date without converting or discarding it.

        Args:
            format: The explicit date format. Only ``%Y-%m-%d`` is supported:
                exactly four ASCII year digits, two month digits and two day
                digits, in the proleptic Gregorian calendar, years 1..9999.

        Returns:
            True for a valid date, False for any other non-null string, and
            null for a null input. Whitespace is not stripped.

        Raises:
            ValueError: If the format is unsupported.
        """
        return IsValidDate(self, format)

    def add(self, other: Expr | LiteralValue) -> Add:
        """Adds numeric row values with the portable semantics of :class:`Add`.

        Args:
            other: A numeric expression or literal of the same numeric family.

        Returns:
            An addition expression, null if either operand is null.
        """
        return Add(self, _as_expr(other))

    def __add__(self, other: Expr | LiteralValue) -> Add:
        """Returns ``self.add(other)``, written ``a + b``."""
        return self.add(other)

    def __radd__(self, other: LiteralValue) -> Add:
        """Returns ``lit(other).add(self)``, written ``value + expression``."""
        return Add(_as_expr(other), self)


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

        Bounds that Python cannot compare, or that use different number
        families, are left to the type rules. Their ordering depends on how
        they are read as values of the operand's type.

        Raises:
            ValueError: If ``low`` is greater than ``high``.
        """
        families = [
            next(
                (kind for kind in (bool, int, float, Decimal) if isinstance(v, kind)),
                None,
            )
            for v in (self.low.value, self.high.value)
        ]
        if (
            all(family in (int, float, Decimal) for family in families)
            and families[0] is not families[1]
        ):
            return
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
        _check_pattern(self.pattern)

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
    """Calendar validity of an exact ISO date string; null where it is null.

    Malformed or impossible non-null dates are False, including empty strings,
    surrounding whitespace, non-ASCII digits, year zero, and timestamp strings.

    Attributes:
        operand: A string expression whose original value remains unchanged.
        format: ``%Y-%m-%d``; other formats are rejected when constructed.
    """

    operand: Expr
    format: str = "%Y-%m-%d"

    def __post_init__(self) -> None:
        """Rejects formats without specified portable calendar semantics.

        Raises:
            ValueError: If ``format`` is not ``%Y-%m-%d``.
        """
        if self.format != "%Y-%m-%d":
            raise ValueError("is_valid_date supports only format='%Y-%m-%d'")

    def __str__(self) -> str:
        """Renders the node as the builder code that creates it."""
        return f"{_receiver(self.operand)}.is_valid_date(format={self.format!r})"


@dataclass(frozen=True, slots=True)
class Add(Expr):
    """Adds two numbers of the same family; null if either operand is null.

    Signed integers of up to 64 bits widen to Int64. Their exact sum must fit
    Int64; overflow is an execution error, never a wrapped or missing value.
    Float32 and Float64 widen to Float64 before addition, using IEEE 754
    arithmetic (including NaN, infinities and overflow to infinity).
    Decimal128 operands must have the same nonnegative scale. The result has
    that scale and precision ``max(left.precision, right.precision) + 1``;
    precision above 38 is rejected before execution. Decimal arithmetic is
    exact, with no rounding. Integer literals must fit Int64, and decimal
    literal precision and scale follow their exact value and written scale.

    Mixed numeric families, unsigned integers, other floating types, and
    other decimal types are rejected rather than implicitly losing precision.
    Untyped nulls adopt the other operand's type; two untyped nulls use Int64.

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

    Floating-point means are approximate; NaN if any value is NaN.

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


# Constructs that regex engines interpret differently, or that only some of
# them support.
_NON_PORTABLE_GROUPS = (
    ("(?=", "lookahead (?=...)"),
    ("(?!", "negative lookahead (?!...)"),
    ("(?<=", "lookbehind (?<=...)"),
    ("(?<!", "negative lookbehind (?<!...)"),
    ("(?P=", "a named backreference (?P=...)"),
    ("(?(", "a conditional group (?(...)"),
    ("(?>", "an atomic group (?>...)"),
)
_PORTABLE_FLAGS = frozenset("msx-")
_INLINE_FLAGS = re.compile(r"\(\?([a-zA-Z-]+)[:)]")
_POSIX_CLASS = re.compile(r":[a-z]+:\]")
_PATTERN_ADVICE = {
    r"\d": "write the characters you mean, such as [0-9]",
    r"\D": "write the characters you mean, such as [^0-9]",
    r"\w": "write the characters you mean, such as [A-Za-z0-9_]",
    r"\W": "write the characters you mean, such as [^A-Za-z0-9_]",
    r"\s": r"write the characters you mean, such as [ \t\r\n]",
    r"\S": r"write the characters you mean, such as [^ \t\r\n]",
    r"\b": "write the characters around the word, such as (^|[^A-Za-z0-9_])",
    r"\B": "write the characters around the word, such as (^|[^A-Za-z0-9_])",
    r"\N": "write the character itself",
    "the inline flag 'i'": "write the cases you accept, such as [Ww]omen",
    "the inline flag 'u'": "remove it; patterns always match text by character",
    "unescaped whitespace in a character class with the inline flag 'x'": (
        r"write whitespace as an escape, such as \x20"
    ),
    "# in a character class with the inline flag 'x'": (r"write a literal # as \#"),
    "non-ASCII whitespace with the inline flag 'x'": (
        r"write whitespace as an escape, such as \u00a0"
    ),
}


def _check_pattern(pattern: str) -> None:
    construct = _non_portable_construct(pattern)
    if construct is not None:
        advice = _PATTERN_ADVICE.get(construct)
        raise ValueError(
            f"pattern {pattern!r} uses {construct}, which regex engines "
            f"interpret differently{'; ' + advice if advice else ''}"
        )
    with warnings.catch_warnings():
        # Python warns about constructs such as [[:digit:]] that it reads
        # differently from other engines.
        warnings.simplefilter("error")
        try:
            re.compile(pattern)
        except (re.error, FutureWarning) as exc:
            raise ValueError(f"pattern {pattern!r} is not valid: {exc}") from exc


def _non_portable_construct(pattern: str) -> str | None:
    """Scans pattern tokens and active flags for constructs outside the subset."""
    index, in_class, after_quantifier = 0, False, False
    verbose, verbose_stack = False, []
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            escaped = pattern[index + 1 : index + 2]
            if f"\\{escaped}" in _PATTERN_ADVICE:
                return f"\\{escaped}"
            if escaped in ("z", "Z"):
                return f"\\{escaped} (use $ for the end of the string)"
            if not in_class and escaped.isdigit() and escaped != "0":
                return f"a backreference \\{escaped}"
            index, after_quantifier = index + 2, False
            continue
        if verbose:
            ignored_whitespace = char in " \t\n\r\v\f" or (
                not char.isascii() and char.isspace()
            )
            if in_class and ignored_whitespace:
                return (
                    "unescaped whitespace in a character class with the inline flag 'x'"
                )
            if in_class and char == "#":
                return "# in a character class with the inline flag 'x'"
            if not in_class and char == "#":
                newline = pattern.find("\n", index)
                index = len(pattern) if newline < 0 else newline + 1
                continue
            if not char.isascii() and char.isspace():
                return "non-ASCII whitespace with the inline flag 'x'"
        if in_class:
            if pattern.startswith("[:", index):
                return "a POSIX character class such as [:digit:]"
            in_class = char != "]"
            index += 1
            continue
        if char == "[":
            index += 1
            index += pattern.startswith("^", index)
            if _POSIX_CLASS.match(pattern, index):
                return "a POSIX character class such as [:digit:]"
            index += pattern.startswith("]", index)  # a leading ] is literal
            in_class, after_quantifier = True, False
            continue
        if pattern.startswith("(?", index):
            for prefix, name in _NON_PORTABLE_GROUPS:
                if pattern.startswith(prefix, index):
                    return name
            flags = _INLINE_FLAGS.match(pattern, index)
            if flags and (unknown := set(flags.group(1)) - _PORTABLE_FLAGS):
                for flag in flags.group(1):
                    if flag in "iu":
                        return f"the inline flag {flag!r}"
                return f"the inline flag {''.join(sorted(unknown))!r}"
            if flags:
                if pattern[flags.end() - 1] == ":":
                    verbose_stack.append(verbose)
                enabled, _, disabled = flags.group(1).partition("-")
                if "x" in enabled:
                    verbose = True
                if "x" in disabled:
                    verbose = False
                index, after_quantifier = flags.end(), False
                continue
        if char == "(":
            verbose_stack.append(verbose)
        elif char == ")" and verbose_stack:
            verbose = verbose_stack.pop()
        if char == "+" and after_quantifier:
            return "a possessive quantifier such as a++"
        after_quantifier = char in "*+?}"
        index += 1
    return None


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

    Raises:
        TypeError: If ``operand`` is not an IR expression.
    """
    return Count(_expression(operand, "count"))


def count_where(predicate: Expr) -> CountWhere:
    """Returns an aggregation counting rows where ``predicate`` is true.

    Args:
        predicate: A boolean expression. Rows where it is null are not counted.

    Raises:
        TypeError: If ``predicate`` is not an IR expression, such as the bool
            that Python's ``==`` returns.
    """
    return CountWhere(_expression(predicate, "count_where"))


def count_true(*predicates: Expr) -> CountTrue:
    """Counts true predicates across columns within each row.

    Args:
        *predicates: Boolean expressions. False and null contribute zero;
            no predicates yields zero.

    Returns:
        A non-null Int64 row expression, not an aggregation across rows.

    Raises:
        TypeError: If a predicate is not an IR expression.
    """
    return CountTrue(tuple(_expression(p, "count_true") for p in predicates))


def is_duplicated(*operands: Expr) -> IsDuplicated:
    """Returns an expression that is true where the operands' key repeats.

    Args:
        *operands: The expressions that form the key.

    Raises:
        ValueError: If no operands are given.
        TypeError: If an operand is not an IR expression.
    """
    return IsDuplicated(tuple(_expression(o, "is_duplicated") for o in operands))


def n_unique(operand: Expr) -> NUnique:
    """Returns an aggregation counting distinct non-null values.

    Raises:
        TypeError: If ``operand`` is not an IR expression.
    """
    return NUnique(_expression(operand, "n_unique"))


def minimum(operand: Expr) -> Minimum:
    """Returns an aggregation of the smallest non-null value.

    Raises:
        TypeError: If ``operand`` is not an IR expression.
    """
    return Minimum(_expression(operand, "minimum"))


def maximum(operand: Expr) -> Maximum:
    """Returns an aggregation of the largest non-null value.

    Raises:
        TypeError: If ``operand`` is not an IR expression.
    """
    return Maximum(_expression(operand, "maximum"))


def mean(operand: Expr) -> Mean:
    """Returns an aggregation of the mean of the non-null values.

    Raises:
        TypeError: If ``operand`` is not an IR expression.
    """
    return Mean(_expression(operand, "mean"))


def validate(node: object, kind: type[Node] = Node) -> None:
    """Checks that a tree is made of IR nodes, as its node types declare.

    Nodes built with the builders always are. A tree built from node classes
    directly, or a rule that returns something else, such as the bool that
    Python's ``==`` gives for ``col("status") == "paid"``, is not, and would
    otherwise fail only when a suite runs.

    Args:
        node: The tree to check.
        kind: The kind of node the root must be, such as ``Agg`` for a
            metric or ``Expr`` for a condition.

    Raises:
        TypeError: If the root, or any operand, is not the kind of node its
            place requires. The message names the operand and its parent.
    """
    if not isinstance(node, kind):
        raise TypeError(f"{_described(node)} is not {_kind_name(kind)}{_hint(node)}")
    for name, required, many in _operand_fields(type(node)):
        value = getattr(node, name)
        for operand in value if many and isinstance(value, tuple) else (value,):
            if not isinstance(operand, required):
                place = f"one of the {name}" if many else f"the {name}"
                raise TypeError(
                    f"{place} of {node} is {_described(operand)}, not "
                    f"{_kind_name(required)}{_hint(operand)}"
                )
            validate(operand, required)


type _OperandFields = tuple[tuple[str, type[Node], bool], ...]
_operand_fields_of: dict[type[Node], _OperandFields] = {}


def _operand_fields(node_type: type[Node]) -> _OperandFields:
    """The fields of a node type declared to hold nodes, or tuples of nodes."""
    if node_type not in _operand_fields_of:
        _operand_fields_of[node_type] = _declared_operands(node_type)
    return _operand_fields_of[node_type]


def _declared_operands(node_type: type[Node]) -> _OperandFields:
    try:
        hints = typing.get_type_hints(node_type)
    except Exception:  # a node type whose annotations cannot be resolved
        return ()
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
    raise TypeError(
        f"{builder} expects an IR expression, got {_described(value)}{_hint(value)}"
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


def _hint(value: object) -> str:
    # Python's == and != compare nodes as values and return a bool.
    return "; compare with .eq(), not ==" if isinstance(value, bool) else ""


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
