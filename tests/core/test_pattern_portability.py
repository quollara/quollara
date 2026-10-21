import polars as pl
import pytest

from quollara.core import ir, reference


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
        "(?x) a # comment\n b",
        "(?ms-x:.)",
    ],
)
def test_explicit_patterns_and_escaped_backslashes_are_accepted(
    pattern: str,
) -> None:
    assert ir.col("text").matches(pattern).pattern == pattern


@pytest.mark.parametrize(
    ("pattern", "construct", "advice"),
    [
        (
            "(?x)[ a]",
            "unescaped whitespace in a character class with the inline flag 'x'",
            r"write whitespace as an escape, such as \x20",
        ),
        (
            "(?x:[\ta])",
            "unescaped whitespace in a character class with the inline flag 'x'",
            r"write whitespace as an escape, such as \x20",
        ),
        (
            "(?x)[#a]",
            "# in a character class with the inline flag 'x'",
            r"write a literal # as \#",
        ),
        (
            "(?x)a\u00a0b",
            "non-ASCII whitespace with the inline flag 'x'",
            r"write whitespace as an escape, such as \u00a0",
        ),
        (
            "(?x)(?-x: )(a)[ b]",
            "unescaped whitespace in a character class with the inline flag 'x'",
            r"write whitespace as an escape, such as \x20",
        ),
    ],
)
def test_verbose_mode_refuses_engine_dependent_whitespace_and_comments(
    pattern: str, construct: str, advice: str
) -> None:
    with pytest.raises(
        ValueError, match="which regex engines interpret differently"
    ) as excinfo:
        ir.col("text").matches(pattern)
    assert str(excinfo.value) == (
        f"pattern {pattern!r} uses {construct}, which regex engines "
        f"interpret differently; {advice}"
    )


@pytest.mark.parametrize(
    ("pattern", "value"),
    [
        ("[ a]", " "),
        ("[#a]", "#"),
        ("a\u00a0b", "a\u00a0b"),
        (r"(?x)[\ a]", " "),
        (r"(?x)[\x20a]", " "),
        (r"(?x)[\ta]", "\t"),
        (r"(?x)[\#a]", "#"),
        (r"(?x)a\u00a0b", "a\u00a0b"),
        ("(?x) a # comment with ) (?x: \u00a0\n b", "ab"),
        ("(?x)(?-x:[ #])", " "),
        ("(?x)(?-x:a\u00a0b)", "a\u00a0b"),
        ("(?x:a)[ #]", "a "),
        ("(?x:(?-x: )(a))(?-x:[ b])", " a "),
    ],
)
def test_explicit_verbose_patterns_and_scoped_flags_agree(
    pattern: str, value: str
) -> None:
    expression = ir.col("text").matches(pattern)
    assert reference.evaluate(expression, [{"text": value}], 0) is True
    assert pl.Series([value]).str.contains(pattern).item() is True
