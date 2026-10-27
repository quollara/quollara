"""The patterns expressions accept: constructs every regex engine reads alike.

:func:`check` refuses the others when an expression is built, and
:func:`for_python` gives the reference evaluator a pattern with the IR's
meaning in Python's ``re``.
"""

from __future__ import annotations

import re
import warnings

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
    ("(?#", "a comment (?#...)"),
)
# Inside a character class, a [ opens a nested class in Rust and Java but is
# literal in Python and RE2; these pairs are set operations in some engines.
_SET_OPERATORS = ("&&", "--", "~~", "||")
_PORTABLE_FLAGS = frozenset("ms-")
_INLINE_FLAGS = re.compile(r"\(\?([a-zA-Z-]+)[:)]")
_POSIX_CLASS = re.compile(r":[a-z]+:\]")
_NO_MINIMUM = re.compile(r"\{,[0-9]*\}")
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
    r"\<": "write < without a backslash",
    r"\>": "write > without a backslash",
    r"an octal escape such as \0": r"write a hex escape, such as \x00",
    "a comment (?#...)": "remove it; write the comment beside the pattern",
    "the inline flag 'i'": "write the cases you accept, such as [Ww]omen",
    "the inline flag 'u'": "remove it; patterns always match text by character",
    "the inline flag 'x'": (
        "remove it; to lay out a long pattern, join Python strings, each with "
        "its own comment"
    ),
    "a repetition with no minimum, such as {,3}": "write the minimum, such as {0,3}",
    "a [ inside a character class": r"write \[ for the character [",
    **{
        f"{operator} inside a character class": (
            f"write {''.join(rf'\{char}' for char in operator)} for the "
            f"characters {operator}"
        )
        for operator in _SET_OPERATORS
    },
}


def check(pattern: str) -> None:
    """Checks that a pattern is valid and uses only the portable subset.

    Args:
        pattern: A regular expression.

    Raises:
        ValueError: If the pattern is invalid, or uses a construct that regex
            engines interpret differently. The message says what to write
            instead, where there is a portable equivalent.
    """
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
    """Scans a pattern, skipping escapes, for constructs outside the subset."""
    index, in_class, after_quantifier = 0, False, False
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            escaped = pattern[index + 1 : index + 2]
            if f"\\{escaped}" in _PATTERN_ADVICE:
                return f"\\{escaped}"
            if escaped in ("z", "Z"):
                return f"\\{escaped} (use $ for the end of the string)"
            if escaped.isdigit():
                if in_class or escaped == "0":
                    return r"an octal escape such as \0"
                return f"a backreference \\{escaped}"
            index, after_quantifier = index + 2, False
            continue
        if in_class:
            if pattern.startswith("[:", index):
                return "a POSIX character class such as [:digit:]"
            if char == "[":
                return "a [ inside a character class"
            if pattern[index : index + 2] in _SET_OPERATORS:
                return f"{pattern[index : index + 2]} inside a character class"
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
                    if flag in "iux":
                        return f"the inline flag {flag!r}"
                return f"the inline flag {''.join(sorted(unknown))!r}"
        if _NO_MINIMUM.match(pattern, index):
            # Python reads {,3} as {0,3}; not every engine does.
            return "a repetition with no minimum, such as {,3}"
        if char == "+" and after_quantifier:
            return "a possessive quantifier such as a++"
        after_quantifier = char in "*+?}"
        index += 1
    return None


def for_python(pattern: str) -> str:
    """Returns the pattern that Python's ``re`` reads with the IR's meaning.

    Args:
        pattern: A pattern that passed :func:`check`.
    """
    # Python's $ also matches before a trailing newline; the IR's does not.
    # Each $ outside a class becomes (?:\Z|(?=\n^)): the end of the string,
    # or a newline that ^ matches after, which happens only in multiline
    # mode, so (?m) and scoped flags keep their meaning without tracking.
    out, index, in_class = [], 0, False
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            out.append(pattern[index : index + 2])
            index += 2
            continue
        if in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
            end = index + 1
            end += pattern.startswith("^", end)
            end += pattern.startswith("]", end)  # a leading ] is literal
            out.append(pattern[index:end])
            index = end
            continue
        elif char == "$":
            char = r"(?:\Z|(?=\n^))"
        out.append(char)
        index += 1
    return "".join(out)
