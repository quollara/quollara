import polars as pl
import pytest

from quollara.core import ir, reference

_LAYOUT = (
    "remove it; to lay out a long pattern, join Python strings, each with its own "
    "comment"
)


@pytest.mark.parametrize("wrapper", ["{}", "^[{}_]$", "[^{}]", "[]{}]"])
@pytest.mark.parametrize(
    ("escape", "construct", "advice"),
    [
        (r"\d", r"\d", "write the characters you mean, such as [0-9]"),
        (r"\D", r"\D", "write the characters you mean, such as [^0-9]"),
        (r"\w", r"\w", "write the characters you mean, such as [A-Za-z0-9_]"),
        (r"\W", r"\W", "write the characters you mean, such as [^A-Za-z0-9_]"),
        (r"\s", r"\s", r"write the characters you mean, such as [ \t\r\n]"),
        (r"\S", r"\S", r"write the characters you mean, such as [^ \t\r\n]"),
        (
            r"\b",
            r"\b",
            "write the characters around the word, such as (^|[^A-Za-z0-9_])",
        ),
        (
            r"\B",
            r"\B",
            "write the characters around the word, such as (^|[^A-Za-z0-9_])",
        ),
        (r"\N{LATIN SMALL LETTER A}", r"\N", "write the character itself"),
        (r"\<", r"\<", "write < without a backslash"),
        (r"\>", r"\>", "write > without a backslash"),
        (r"\0", r"an octal escape such as \0", r"write a hex escape, such as \x00"),
        (r"\012", r"an octal escape such as \0", r"write a hex escape, such as \x00"),
    ],
)
def test_nonportable_escapes_explain_explicit_replacement(
    wrapper: str, escape: str, construct: str, advice: str
) -> None:
    pattern = wrapper.format(escape)
    with pytest.raises(
        ValueError, match="which regex engines interpret differently"
    ) as excinfo:
        ir.col("text").matches(pattern)
    assert str(excinfo.value) == (
        f"pattern {pattern!r} uses {construct}, which regex engines "
        f"interpret differently; {advice}"
    )


@pytest.mark.parametrize(
    ("pattern", "flag", "advice"),
    [
        ("(?i)women", "i", "write the cases you accept, such as [Ww]omen"),
        ("(?i:women)", "i", "write the cases you accept, such as [Ww]omen"),
        ("(?mi:women)", "i", "write the cases you accept, such as [Ww]omen"),
        ("(?-i:women)", "i", "write the cases you accept, such as [Ww]omen"),
        ("(?u)women", "u", "remove it; patterns always match text by character"),
        ("(?u:women)", "u", "remove it; patterns always match text by character"),
        ("(?mu:women)", "u", "remove it; patterns always match text by character"),
        ("(?x)wo men", "x", _LAYOUT),
        ("(?x:wo men)", "x", _LAYOUT),
        ("(?mx)wo men", "x", _LAYOUT),
        ("(?m-x:women)", "x", _LAYOUT),
    ],
)
def test_nonportable_flags_explain_explicit_replacement(
    pattern: str, flag: str, advice: str
) -> None:
    with pytest.raises(
        ValueError, match="which regex engines interpret differently"
    ) as excinfo:
        ir.col("text").matches(pattern)
    assert str(excinfo.value) == (
        f"pattern {pattern!r} uses the inline flag {flag!r}, which regex "
        f"engines interpret differently; {advice}"
    )


@pytest.mark.parametrize(
    "pattern",
    [
        r"^[0-9]+$",
        r"^[A-Za-z0-9_]+$",
        r"[^ \t\r\n]",
        r"\.",
        r"\\d",
        r"[\\d]",
        r"\\w",
        r"\\s",
        r"\\b",
        r"\\N",
        r"[(?i)]",
        "(?m)^a$",
        "(?s).",
        "(?m-s:.)",
        "^a{0,3}$",
        "^a{2,}$",
        "[{,3}]",
        r"\{,3}",
    ],
)
def test_explicit_patterns_and_escaped_backslashes_are_accepted(
    pattern: str,
) -> None:
    assert ir.col("text").matches(pattern).pattern == pattern


def test_a_digit_escape_in_a_class_is_an_octal_escape() -> None:
    with pytest.raises(ValueError, match=r"uses an octal escape such as \\0"):
        ir.col("text").matches(r"[\1]")


def test_an_inline_comment_is_refused() -> None:
    with pytest.raises(ValueError, match="interpret differently") as excinfo:
        ir.col("text").matches("a(?#note)")
    assert str(excinfo.value) == (
        "pattern 'a(?#note)' uses a comment (?#...), which regex engines interpret "
        "differently; remove it; write the comment beside the pattern"
    )


@pytest.mark.parametrize("pattern", ["^a{,3}$", "^a{,}$", "(a{,3})"])
def test_a_repetition_with_no_minimum_is_refused(pattern: str) -> None:
    with pytest.raises(ValueError, match="interpret differently") as excinfo:
        ir.col("text").matches(pattern)
    assert str(excinfo.value) == (
        f"pattern {pattern!r} uses a repetition with no minimum, such as {{,3}}, "
        "which regex engines interpret differently; write the minimum, such as "
        "{0,3}"
    )


@pytest.mark.parametrize(
    ("pattern", "value"),
    [
        ("[ a]", " "),
        ("[#a]", "#"),
        ("a b", "a b"),
        ("a#b", "a#b"),
        ("a\u00a0b", "a\u00a0b"),
    ],
)
def test_whitespace_and_hash_match_themselves(pattern: str, value: str) -> None:
    expression = ir.col("text").matches(pattern)
    assert reference.evaluate(expression, [{"text": value}], 0) is True
    assert pl.Series([value]).str.contains(pattern).item() is True
