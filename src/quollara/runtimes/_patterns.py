"""Portable regular expressions, written in each engine's regex flavour.

A pattern the IR accepts (see :mod:`quollara.core._patterns`) is parsed once
into a small tree, in which every ``^``, ``$`` and ``.`` already knows the
flags that apply to it. A :class:`Flavour` renders the tree so that its
engine matches exactly where the IR does: ``$`` only at the end of the text
(or, in multiline mode, before a newline), ``.`` any character but a newline
(any character under ``s``), every escape a fixed character. A new regex
flavour is a new subclass; a dialect only names the flavour it speaks.

Matching is a search: the pattern matches anywhere in the text unless it is
anchored. Which match a lazy quantifier would choose never changes whether
there is one, so quantifiers are rendered greedy, and every group is a plain
group.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from quollara.core.errors import ErrorType, QuollaraError


class UnsupportedPatternError(QuollaraError):
    """A pattern a flavour cannot write with the IR's meaning."""

    error_type = ErrorType.NOT_SUPPORTED


# The tree.


@dataclass(frozen=True, slots=True)
class Char:
    """One character, by its code point."""

    code: int


@dataclass(frozen=True, slots=True)
class Any:
    """``.``: any character but a newline, or any at all under ``s``."""

    dotall: bool


@dataclass(frozen=True, slots=True)
class Start:
    r"""``^`` or ``\\A``: the start of the text, or of a line under ``m``."""

    multiline: bool


@dataclass(frozen=True, slots=True)
class End:
    """``$``: the end of the text, or before a newline under ``m``."""

    multiline: bool


@dataclass(frozen=True, slots=True)
class Set:
    """A character class: ranges of code points, inclusive, maybe negated."""

    negated: bool
    ranges: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class Group:
    """A group, whatever its kind: what it holds, matched as one."""

    body: Node


@dataclass(frozen=True, slots=True)
class Sequence:
    """Parts matched one after another; empty matches the empty text."""

    parts: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Either:
    """Alternatives, ``a|b``."""

    options: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Repeat:
    """A part repeated from ``low`` to ``high`` times; no limit if None."""

    part: Node
    low: int
    high: int | None


type Node = Char | Any | Start | End | Set | Group | Sequence | Either | Repeat


# Parsing.

_ESCAPES = {"a": 0x07, "f": 0x0C, "n": 0x0A, "r": 0x0D, "t": 0x09, "v": 0x0B}
_HEX = {"x": 2, "u": 4, "U": 8}
_REPEAT = re.compile(r"\{([0-9]+)(?:(,)([0-9]*))?\}")
_FLAGS = re.compile(r"\(\?([ms]*)(?:-([ms]*))?([:)])")


def parse(pattern: str) -> Node:
    """Parses a pattern the IR accepts.

    Args:
        pattern: A pattern that passed the IR's portability check, which
            also compiled it with Python's ``re``.

    Returns:
        Its tree, with each anchor and dot carrying the flags it is under.
    """
    parser = _Parser(pattern)
    tree = parser.alternation(multiline=False, dotall=False, top=True)
    assert parser.index == len(pattern), pattern
    return tree


class _Parser:
    def __init__(self, pattern: str) -> None:
        self.pattern = pattern
        self.index = 0

    def peek(self, text: str) -> bool:
        return self.pattern.startswith(text, self.index)

    def alternation(self, *, multiline: bool, dotall: bool, top: bool = False) -> Node:
        if top:
            # Python takes flags for the whole pattern only at its start.
            while (found := _FLAGS.match(self.pattern, self.index)) and found[3] == ")":
                multiline = multiline or "m" in found[1]
                dotall = dotall or "s" in found[1]
                self.index = found.end()
        options = [self.sequence(multiline=multiline, dotall=dotall)]
        while self.peek("|"):
            self.index += 1
            options.append(self.sequence(multiline=multiline, dotall=dotall))
        return options[0] if len(options) == 1 else Either(tuple(options))

    def sequence(self, *, multiline: bool, dotall: bool) -> Node:
        parts: list[Node] = []
        while (
            self.index < len(self.pattern) and not self.peek("|") and not self.peek(")")
        ):
            part = self.atom(multiline=multiline, dotall=dotall)
            parts.append(self.quantified(part))
        return parts[0] if len(parts) == 1 else Sequence(tuple(parts))

    def quantified(self, part: Node) -> Node:
        while True:
            char = self.pattern[self.index : self.index + 1]
            high: int | None
            if char in ("*", "+", "?"):
                self.index += 1
                low, high = {"*": (0, None), "+": (1, None), "?": (0, 1)}[char]
            elif (found := _REPEAT.match(self.pattern, self.index)) is not None:
                self.index = found.end()
                low = int(found[1])
                high = low if found[2] is None else int(found[3]) if found[3] else None
            else:
                return part
            if self.peek("?"):
                self.index += 1  # lazy: the same matches exist
            part = Repeat(part, low, high)

    def atom(self, *, multiline: bool, dotall: bool) -> Node:
        char = self.pattern[self.index]
        if char == "(":
            return self.group(multiline=multiline, dotall=dotall)
        if char == "[":
            return self.character_set()
        self.index += 1
        if char == ".":
            return Any(dotall)
        if char == "^":
            return Start(multiline)
        if char == "$":
            return End(multiline)
        if char == "\\":
            escaped = self.pattern[self.index]
            if escaped == "A":
                self.index += 1
                return Start(False)
            return Char(self.escape())
        return Char(ord(char))

    def group(self, *, multiline: bool, dotall: bool) -> Node:
        self.index += 1
        if self.peek("?:"):
            self.index += 2
        elif self.peek("?P<"):
            self.index = self.pattern.index(">", self.index) + 1
        elif (found := _FLAGS.match(self.pattern, self.index - 1)) is not None:
            on, off = found[1], found[2] or ""
            multiline = ("m" in on or multiline) and "m" not in off
            dotall = ("s" in on or dotall) and "s" not in off
            self.index = found.end()
        body = self.alternation(multiline=multiline, dotall=dotall)
        assert self.peek(")"), self.pattern
        self.index += 1
        return Group(body)

    def escape(self) -> int:
        """Reads the escape after a backslash, as the character it is."""
        escaped = self.pattern[self.index]
        self.index += 1
        if escaped in _ESCAPES:
            return _ESCAPES[escaped]
        if escaped in _HEX:
            width = _HEX[escaped]
            code = int(self.pattern[self.index : self.index + width], 16)
            self.index += width
            return code
        # Any other escape the IR accepts is a character standing for itself.
        return ord(escaped)

    def character_set(self) -> Set:
        self.index += 1
        negated = self.peek("^")
        self.index += negated
        ranges: list[tuple[int, int]] = []
        first = True
        while first or not self.peek("]"):
            first = False
            low = self.member()
            if self.peek("-") and not self.pattern.startswith("-]", self.index):
                self.index += 1
                ranges.append((low, self.member()))
            else:
                ranges.append((low, low))
        self.index += 1
        return Set(negated, tuple(ranges))

    def member(self) -> int:
        char = self.pattern[self.index]
        self.index += 1
        if char == "\\":
            return self.escape()
        return ord(char)


# Rendering.


@dataclass(frozen=True, slots=True)
class Translated:
    """A pattern in one engine's flavour.

    Attributes:
        text: The pattern.
        multiline: For a flavour whose ``m`` flag applies to a whole pattern,
            whether the engine must match with it; always False otherwise.
    """

    text: str
    multiline: bool = False


class Flavour:
    """How one family of regex engines writes the IR's meaning.

    Subclasses override what differs; the defaults are Java's.
    """

    #: Characters that must be escaped outside a character class.
    special = frozenset(r"\.^$|?*+()[]{}")
    #: Characters that must be escaped inside a character class: Java and ICU
    #: read [ as a nested class and && as an intersection.
    special_in_set = frozenset(r"\]^-[&")

    def translate(self, pattern: str) -> Translated:
        """Writes a pattern the IR accepts in this flavour.

        Raises:
            UnsupportedPatternError: If this flavour cannot write it exactly.
        """
        return Translated(self.render(parse(pattern)))

    def render(self, node: Node) -> str:
        match node:
            case Char(code):
                return self.char(code)
            case Any(dotall):
                return self.any(dotall)
            case Start(multiline):
                return self.start(multiline)
            case End(multiline):
                return self.end(multiline)
            case Set():
                return self.character_set(node)
            case Group(body):
                return self.group(self.render(body))
            case Sequence(parts):
                return "".join(self.render(part) for part in parts)
            case Either(options):
                return "|".join(self.render(option) for option in options)
            case Repeat(part, low, high):
                return self.repeat(self.render(part), part, low, high)

    def char(self, code: int) -> str:
        character = chr(code)
        if character in self.special:
            return "\\" + character
        if 0x20 <= code < 0x7F:
            return character
        return self.code(code)

    def code(self, code: int) -> str:
        """A character by its code point, as an escape."""
        return f"\\x{{{code:X}}}"

    def set_member(self, code: int) -> str:
        character = chr(code)
        if character in self.special_in_set or character == "\\":
            return "\\" + character
        if 0x20 <= code < 0x7F:
            return character
        return self.code(code)

    def character_set(self, node: Set) -> str:
        members = "".join(
            self.set_member(low)
            if low == high
            else f"{self.set_member(low)}-{self.set_member(high)}"
            for low, high in node.ranges
        )
        return f"[{'^' if node.negated else ''}{members}]"

    def any(self, dotall: bool) -> str:
        return "(?s:.)" if dotall else "[^\\n]"

    def start(self, multiline: bool) -> str:
        return r"(?:\A|(?<=\n))" if multiline else r"\A"

    def end(self, multiline: bool) -> str:
        return r"(?:\z|(?=\n))" if multiline else r"\z"

    def group(self, body: str) -> str:
        return f"(?:{body})"

    def repeat(self, body: str, part: Node, low: int, high: int | None) -> str:
        if not isinstance(part, (Char, Any, Set, Group)):
            body = self.group(body)
        if (low, high) == (0, None):
            quantifier = "*"
        elif (low, high) == (1, None):
            quantifier = "+"
        elif (low, high) == (0, 1):
            quantifier = "?"
        elif high is None:
            quantifier = f"{{{low},}}"
        elif low == high:
            quantifier = f"{{{low}}}"
        else:
            quantifier = f"{{{low},{high}}}"
        return body + quantifier


class Java(Flavour):
    r"""Java's ``java.util.regex`` and ICU's, as Spark, Trino and MySQL use.

    ``.`` and line ends are written out, since these engines end lines at
    ``\\r`` and Unicode line breaks too.
    """


class RE2(Flavour):
    """RE2, as BigQuery uses, and Rust's regex, as Polars uses.

    They have no lookarounds, but their own multiline anchors: ``(?m:^)``
    and ``(?m:$)`` are the IR's, and ``$`` without ``m`` is the end of the
    text alone.
    """

    def start(self, multiline: bool) -> str:
        return "(?m:^)" if multiline else r"\A"

    def end(self, multiline: bool) -> str:
        return "(?m:$)" if multiline else r"\z"


class PostgreSQL(Flavour):
    r"""PostgreSQL's advanced regular expressions, matched with ``~``.

    Without newline-sensitive matching, which is PostgreSQL's default, ``^``
    and ``$`` are the ends of the text and ``.`` matches a newline. Escapes
    are fixed-width: ``\\x`` would read every hex digit after it.
    """

    def code(self, code: int) -> str:
        return f"\\u{code:04X}" if code <= 0xFFFF else f"\\U{code:08X}"

    def any(self, dotall: bool) -> str:
        return "." if dotall else "[^\\n]"

    def start(self, multiline: bool) -> str:
        return r"(?:^|(?<=\n))" if multiline else "^"

    def end(self, multiline: bool) -> str:
        return r"(?:$|(?=\n))" if multiline else "$"

    def repeat(self, body: str, part: Node, low: int, high: int | None) -> str:
        if max(low, high or 0) > 255:
            raise UnsupportedPatternError(
                "postgres repeats a part at most 255 times in a pattern"
            )
        return super().repeat(body, part, low, high)


class Posix(Flavour):
    r"""POSIX extended regular expressions, as Snowflake's REGEXP functions.

    POSIX has no lookarounds and no escapes for characters: every character
    is written as itself, metacharacters escaped (Snowflake also reads
    escapes inside a class), and the ``m`` flag applies to the whole pattern,
    as a parameter of the function. A pattern whose anchors are under ``m``
    in one place and not in another cannot be written. ``.`` matches any
    character but a newline unless the ``s`` parameter is given, which it
    never is: a dot under ``s`` is written as ``(.|\\n)``.
    """

    # Snowflake reads escapes inside a class, as POSIX itself does not.
    special_in_set = frozenset("]^-\\")

    def translate(self, pattern: str) -> Translated:
        tree = parse(pattern)
        anchors = {
            node.multiline for node in _walk(tree) if isinstance(node, (Start, End))
        }
        if len(anchors) > 1:
            raise UnsupportedPatternError(
                "snowflake applies the m flag to a whole pattern, and this "
                "pattern uses it for only some of its anchors"
            )
        return Translated(self.render(tree), multiline=anchors == {True})

    def char(self, code: int) -> str:
        character = chr(code)
        return "\\" + character if character in self.special else character

    def set_member(self, code: int) -> str:
        character = chr(code)
        return "\\" + character if character in self.special_in_set else character

    def any(self, dotall: bool) -> str:
        return "(.|\n)" if dotall else "."

    def start(self, multiline: bool) -> str:
        return "^"

    def end(self, multiline: bool) -> str:
        return "$"

    def group(self, body: str) -> str:
        return f"({body})"


def _walk(node: Node) -> list[Node]:
    found: list[Node] = [node]
    match node:
        case Group(body):
            found += _walk(body)
        case Sequence(parts):
            for part in parts:
                found += _walk(part)
        case Either(options):
            for option in options:
                found += _walk(option)
        case Repeat(part, _, _):
            found += _walk(part)
    return found


JAVA = Java()
"""Spark, Trino and MySQL (ICU)."""
RE2_FLAVOUR = RE2()
"""BigQuery, and Polars (Rust's regex)."""
POSTGRESQL = PostgreSQL()
"""PostgreSQL."""
POSIX = Posix()
"""Snowflake."""
