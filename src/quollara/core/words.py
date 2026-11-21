"""How declarations are written in words, for descriptions and reports.

Values appear as the user wrote them, and simple conditions as plain words.
Anything else is shown as the builder code that creates it, so a
description never says less than the declaration does.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from quollara.core import ir

if TYPE_CHECKING:
    from quollara.core.rule import Rule

_COMPARED_WITH_A_VALUE = {
    ir.CompareOp.EQ: "is",
    ir.CompareOp.NE: "is not",
    ir.CompareOp.LT: "<",
    ir.CompareOp.LE: "≤",
    ir.CompareOp.GT: ">",
    ir.CompareOp.GE: "≥",
}
_COMPARED_WITH_A_COLUMN = {
    **_COMPARED_WITH_A_VALUE,
    ir.CompareOp.EQ: "=",
    ir.CompareOp.NE: "≠",
}
# A value compared with a column reads as the column compared with the value.
_TURNED_ROUND = {
    ir.CompareOp.EQ: ir.CompareOp.EQ,
    ir.CompareOp.NE: ir.CompareOp.NE,
    ir.CompareOp.LT: ir.CompareOp.GT,
    ir.CompareOp.LE: ir.CompareOp.GE,
    ir.CompareOp.GT: ir.CompareOp.LT,
    ir.CompareOp.GE: ir.CompareOp.LE,
}


def written(value: object) -> str:
    r"""Returns a value as a description shows it: as the user wrote it.

    Text is quoted but never escaped, so a pattern such as ``^[0-9]{3}$`` reads
    exactly as it was given, and can be copied back. Other values appear as
    they print: ``2026-01-01``, ``12.50``, ``True``.

    Args:
        value: A pattern, an allowed value, or a bound.

    Returns:
        Text in single quotes (double quotes if it contains a single quote),
        or any other value's string form.
    """
    if isinstance(value, str):
        quote = '"' if "'" in value and '"' not in value else "'"
        return f"{quote}{value}{quote}"
    return str(value)


_SINGULAR = {"are": "is", "have": "has", "do": "does"}


def agreeing(count: int, phrase: str) -> str:
    """Returns a phrase whose first word, a verb, agrees with a count.

    Phrases are written for many, such as ``"are outside [0, 10]"`` or
    ``"do not match"``; for a count of 1 the verb is singular: ``"is
    outside [0, 10]"``, ``"does not match"``. Zero, like any other count,
    takes the plural.

    Args:
        count: How many the phrase is about.
        phrase: The phrase, its verb first, in the plural.
    """
    if count != 1:
        return phrase
    verb, _, rest = phrase.partition(" ")
    singular = _SINGULAR.get(verb)
    if singular is None:
        singular = verb + ("es" if verb.endswith(("ch", "sh", "s", "x")) else "s")
    return f"{singular} {rest}" if rest else singular


LISTED = 5
"""How many values a statement lists before saying how many more."""


def listed(values: Sequence[Any], write: Callable[[Any], str] = written) -> str:
    """Returns up to five values as written, then how many more there are.

    Args:
        values: The values to list, such as an allowed set.
        write: How to write one value.

    Returns:
        Such as ``"'new', 'paid' and 3 more"``.
    """
    shown = ", ".join(write(value) for value in values[:LISTED])
    if len(values) > LISTED:
        shown += f" and {len(values) - LISTED} more"
    return shown


def in_words(condition: ir.Expr) -> str:
    """Returns a condition in words, or as builder code where it has none.

    Conditions with words:

    - a value compared with a value, a set of values, a range, a tolerance,
      a pattern or a date format, either way round, and those negated with
      ``~``: ``status is not 'paid'``, ``sku does not match '^X'``;
    - a value missing or present, and a true or false boolean;
    - two conditions compared with ``eq`` or ``ne``: ``a is missing exactly
      when b is missing``, ``either a is missing or b is missing, not
      both``;
    - how many of some conditions are true, with ``count_true``:
      ``exactly 1 of (a is 'x'; b is 'x') is true``;
    - a condition on every item of a list, or on at least one:
      ``item.quantity > 0 for every item in order.items``;
    - these joined with ``&`` and ``|``, and any of them negated:
      ``not (lat is 0 and lon is 0)``.

    A value is a column, a struct field or a list item, written as a path
    (``order.items[0].quantity``), a string's length, a list's number of
    items, or, where a number is compared, values added together:
    ``subtotal + tax``. Anything else is the builder code that creates it,
    so a description never says less than the declaration does.

    Example::

        in_words(col("status").eq("paid"))          # "status is 'paid'"
        in_words(lit(5).lt(col("quantity")))        # "quantity > 5"
        in_words(col("amount").gt(0) & col("ts").is_not_null())
        # "amount > 0 and ts is present"
        in_words((col("subtotal") + col("tax")).near(col("total"), within=0.005))
        # "subtotal + tax is within 0.005 of total"
        in_words(col("sku").str_len().eq(8))       # "length of sku is 8"
        in_words(is_duplicated(col("sku")))         # "is_duplicated(col('sku'))"

    Args:
        condition: A boolean IR expression.
    """
    words = _condition(condition, ())
    return str(condition) if words is None else words


def statement(rule: Rule) -> str:
    """Returns a rule's statement, with the rows it is limited to.

    Equivalent to calling the rule's public ``describe()`` method.

    Args:
        rule: The rule to state.

    Returns:
        The statement.
    """
    return rule.describe()


# The nodes that are conditions, whatever their operands' types.
_CONDITIONS = (
    ir.Compare,
    ir.Near,
    ir.IsIn,
    ir.Between,
    ir.RegexMatch,
    ir.IsValidDate,
    ir.IsNull,
    ir.Not,
    ir.And,
    ir.Or,
    ir.ListAll,
    ir.ListAny,
    ir.IsDuplicated,
    ir.Fails,
)

# How many of some conditions are true, compared with a number.
_COUNTED = {
    ir.CompareOp.EQ: "exactly",
    ir.CompareOp.NE: "not exactly",
    ir.CompareOp.LT: "fewer than",
    ir.CompareOp.LE: "at most",
    ir.CompareOp.GT: "more than",
    ir.CompareOp.GE: "at least",
}

_NEGATED = {ir.CompareOp.EQ: ir.CompareOp.NE, ir.CompareOp.NE: ir.CompareOp.EQ}


def _condition(node: ir.Expr, names: tuple[str, ...]) -> str | None:
    # A condition in words, or None. Names are the list items in scope,
    # the nearest first, as Element's depth counts them.
    match node:
        case ir.Compare(op, left, right):
            return _compared(op, left, right, names)
        case ir.IsIn(ir.CountTrue(predicates), values):
            numbers = [value.value for value in values]
            if _are_counts(numbers):
                shown = [str(number) for number in numbers]
                amount = (
                    shown[0]
                    if len(shown) == 1
                    else f"{', '.join(shown[:-1])} or {shown[-1]}"
                )
                return _count(amount, numbers == [1], predicates, names)
        case ir.IsIn(operand, values) if (term := _term(operand, names)) is not None:
            listed = ", ".join(written(value.value) for value in values)
            return f"{term} is one of {listed}"
        case ir.Between(ir.CountTrue(predicates), ir.Lit(low), ir.Lit(high)) if (
            _are_counts([low, high])
        ):
            return _count(f"between {low} and {high}", False, predicates, names)
        case ir.Between(operand, ir.Lit(low), ir.Lit(high)) if (
            term := _term(operand, names)
        ) is not None:
            return f"{term} is between {written(low)} and {written(high)}"
        case ir.RegexMatch(operand, pattern) if (
            path := _path(operand, names)
        ) is not None:
            return f"{path} matches {written(pattern)}"
        case ir.IsValidDate(operand) if (path := _path(operand, names)) is not None:
            return f"{path} is a date written {node.layout.written}"
        case ir.IsNull(operand) if (path := _path(operand, names)) is not None:
            return (
                f"{path} is missing (including NaN)"
                if node.nan_is_missing
                else f"{path} is missing"
            )
        case ir.Near(left, right, within):
            term = _sum(left, names)
            other = (
                written(right.value)
                if isinstance(right, ir.Lit)
                else _sum(right, names)
            )
            if term is not None and other is not None:
                if within is None:
                    return f"{term} = {other}, up to float rounding"
                return f"{term} is within {written(within)} of {other}"
        case ir.Not(operand):
            return _negated(operand, names)
        case ir.And(left, right):
            first, second = _joined(left, ir.Or, names), _joined(right, ir.Or, names)
            if first is not None and second is not None:
                return f"{first} and {second}"
        case ir.Or(left, right):
            first, second = _joined(left, ir.And, names), _joined(right, ir.And, names)
            if first is not None and second is not None:
                return f"{first} or {second}"
        case ir.ListAll(operand, predicate) | ir.ListAny(operand, predicate):
            path = _path(operand, names)
            item = "item" if not names else f"item{len(names) + 1}"
            body = _closed(predicate, (item, *names))
            if path is not None and body is not None:
                each = "every" if isinstance(node, ir.ListAll) else "at least one"
                return f"{body} for {each} {item} in {path}"
        case _ if (path := _path(node, names)) is not None:
            # A boolean value on its own is a condition.
            return f"{path} is true"
    return None


def _compared(
    op: ir.CompareOp, left: ir.Expr, right: ir.Expr, names: tuple[str, ...]
) -> str | None:
    # A comparison: of values, or of a count of true conditions with a
    # number, or of two conditions.
    if isinstance(left, ir.Lit) and not isinstance(right, ir.Lit):
        op, left, right = _TURNED_ROUND[op], right, left
    if isinstance(left, ir.CountTrue) and isinstance(right, ir.Lit):
        if _are_counts([right.value]):
            amount = f"{_COUNTED[op]} {right.value}"
            if op is ir.CompareOp.EQ and right.value == 0:
                amount = "none"
            elif op is ir.CompareOp.EQ and right.value == len(left.predicates):
                amount = "all"
            return _count(amount, right.value == 1, left.predicates, names)
        return None
    if isinstance(left, _CONDITIONS) and isinstance(right, _CONDITIONS):
        if op is ir.CompareOp.EQ:
            first, second = _closed(left, names), _closed(right, names)
            if first is not None and second is not None:
                return f"{first} exactly when {second}"
        elif op is ir.CompareOp.NE:
            first, second = _closed(left, names), _closed(right, names)
            if first is not None and second is not None:
                return f"either {first} or {second}, not both"
        return None
    term = _term(left, names)
    if term is not None and isinstance(right, ir.Lit):
        return f"{term} {_COMPARED_WITH_A_VALUE[op]} {written(right.value)}"
    other = _term(right, names)
    if term is not None and other is not None:
        return f"{term} {_COMPARED_WITH_A_COLUMN[op]} {other}"
    return None


def _negated(operand: ir.Expr, names: tuple[str, ...]) -> str | None:
    # "~" in words: the negative of a simple condition, or "not (...)".
    match operand:
        case ir.IsNull(value) if (path := _path(value, names)) is not None:
            return (
                f"{path} is present (excluding NaN)"
                if operand.nan_is_missing
                else f"{path} is present"
            )
        case ir.Compare(op, left, right) if op in _NEGATED:
            return _compared(_NEGATED[op], left, right, names)
        case ir.IsIn(value, values) if (term := _term(value, names)) is not None:
            listed = ", ".join(written(value.value) for value in values)
            return f"{term} is not one of {listed}"
        case ir.Between(value, ir.Lit(low), ir.Lit(high)) if (
            term := _term(value, names)
        ) is not None:
            return f"{term} is not between {written(low)} and {written(high)}"
        case ir.RegexMatch(value, pattern) if (path := _path(value, names)) is not None:
            return f"{path} does not match {written(pattern)}"
        case ir.IsValidDate(value) if (path := _path(value, names)) is not None:
            return f"{path} is not a date written {operand.layout.written}"
        case _ if (path := _path(operand, names)) is not None:
            return f"{path} is false"
    words = _condition(operand, names)
    return None if words is None else f"not ({words})"


def _count(
    amount: str, one: bool, predicates: tuple[ir.Expr, ...], names: tuple[str, ...]
) -> str | None:
    # "exactly 1 of (a is present; b is present) is true".
    listed = [_condition(predicate, names) for predicate in predicates]
    if not listed or any(words is None for words in listed):
        return None
    verb = "is" if one or amount == "none" else "are"
    return f"{amount} of ({'; '.join(str(words) for words in listed)}) {verb} true"


def _are_counts(values: Sequence[object]) -> bool:
    return all(isinstance(v, int) and not isinstance(v, bool) for v in values)


def _path(operand: ir.Expr, names: tuple[str, ...]) -> str | None:
    # A column, a field of a struct, a list item, or an item of the list a
    # condition is on, as a path: "order.items[0].quantity".
    match operand:
        case ir.Col(name):
            return name
        case ir.Element(depth) if depth < len(names):
            return names[depth]
        case ir.Field(value, name) if (path := _path(value, names)) is not None:
            return f"{path}.{name}"
        case ir.ListGet(value, index) if (path := _path(value, names)) is not None:
            return f"{path}[{index}]"
    return None


def _term(operand: ir.Expr, names: tuple[str, ...]) -> str | None:
    # A value that is compared: a path, a length, or a sum of paths.
    match operand:
        case ir.StrLen(value) if (path := _path(value, names)) is not None:
            return f"length of {path}"
        case ir.ListLen(value) if (path := _path(value, names)) is not None:
            return f"number of items in {path}"
    return _sum(operand, names)


def _sum(operand: ir.Expr, names: tuple[str, ...]) -> str | None:
    # A path, a number, or arithmetic on them, such as "quantity × price".
    found = _arithmetic(operand, names)
    return None if found is None else found[0]


# How tightly words bind: an operand of looser words is parenthesized.
_SUMS, _PRODUCTS, _SIGNED, _ATOMS = 1, 2, 3, 4


def _arithmetic(operand: ir.Expr, names: tuple[str, ...]) -> tuple[str, int] | None:
    def tight(node: ir.Expr, level: int) -> str | None:
        found = _arithmetic(node, names)
        if found is None:
            return None
        text, binds = found
        return text if binds >= level else f"({text})"

    match operand:
        case ir.Add(left, right) | ir.Sub(left, right):
            sign = "+" if isinstance(operand, ir.Add) else "−"
            first = tight(left, _SUMS)
            second = tight(right, _SUMS if isinstance(operand, ir.Add) else _PRODUCTS)
            if first is None or second is None:
                return None
            return f"{first} {sign} {second}", _SUMS
        case ir.Mul(left, right) | ir.Div(left, right):
            sign = "×" if isinstance(operand, ir.Mul) else "÷"
            first = tight(left, _PRODUCTS)
            second = tight(right, _PRODUCTS if isinstance(operand, ir.Mul) else _SIGNED)
            if first is None or second is None:
                return None
            return f"{first} {sign} {second}", _PRODUCTS
        case ir.Neg(value):
            inner = tight(value, _ATOMS)
            return None if inner is None else (f"−{inner}", _SIGNED)
        case ir.Abs(value):
            found = _arithmetic(value, names)
            return None if found is None else (f"|{found[0]}|", _ATOMS)
        case ir.Lit(value) if isinstance(
            value, int | float | Decimal
        ) and not isinstance(value, bool):
            return written(value), _ATOMS
    path = _path(operand, names)
    return None if path is None else (path, _ATOMS)


def _open(node: ir.Expr) -> bool:
    # Words whose end is not marked, so that what follows them could be
    # read as part of them: "... for every item in xs", "a exactly when b",
    # "either a or b, not both".
    return isinstance(node, ir.ListAll | ir.ListAny) or (
        isinstance(node, ir.Compare)
        and isinstance(node.left, _CONDITIONS)
        and isinstance(node.right, _CONDITIONS)
    )


def _closed(node: ir.Expr, names: tuple[str, ...]) -> str | None:
    # A condition inside another's words, parenthesized if it is joined or
    # open.
    words = _condition(node, names)
    if words is not None and (isinstance(node, ir.And | ir.Or) or _open(node)):
        return f"({words})"
    return words


def _joined(
    operand: ir.Expr, other: type[ir.And | ir.Or], names: tuple[str, ...]
) -> str | None:
    # "a and (b or c)": the other connective, and open words, are
    # parenthesized, so the words group as the condition does. Outside a
    # list's items, an operand without words is its builder code.
    words = _condition(operand, names)
    if words is None:
        return None if names else str(operand)
    return f"({words})" if isinstance(operand, other) or _open(operand) else words
