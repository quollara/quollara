import pytest

from quollara.core import ir, reference

_LAYOUT = (
    "remove it; to lay out a long pattern, join Python strings, each with its own "
    "comment"
)


class TestCheck:
    @pytest.mark.parametrize(
        ("pattern", "construct"),
        [
            ("(?=M)", "lookahead"),
            ("(?!M)", "negative lookahead"),
            ("(?<=M)", "lookbehind"),
            ("(?<!M)", "negative lookbehind"),
            (r"([A-Za-z0-9_])\1", r"a backreference \1"),
            ("(?P<x>a)(?P=x)", "a named backreference"),
            (r"^A\Z", r"\Z (use $ for the end of the string)"),
            (r"^A\z", r"\z (use $ for the end of the string)"),
            ("[[:digit:]]", "a POSIX character class"),
            ("[:digit:]", "a POSIX character class"),
            ("(?>a)", "an atomic group"),
            ("a++", "a possessive quantifier"),
            ("(a)?(?(1)b)", "a conditional group"),
            ("(?a)x", "the inline flag 'a'"),
        ],
    )
    def test_non_portable_patterns_are_rejected(
        self, pattern: str, construct: str
    ) -> None:
        with pytest.raises(
            ValueError, match="which regex engines interpret differently"
        ) as excinfo:
            ir.col("p").matches(pattern)

        assert construct in str(excinfo.value)

    def test_invalid_pattern_is_rejected(self) -> None:
        with pytest.raises(ValueError, match=r"pattern '\(' is not valid"):
            ir.col("p").matches("(")

    @pytest.mark.parametrize(
        "pattern",
        [
            r"^M[0-9][A-Z] [0-9][A-Z][0-9]$",
            "[Aa][Bb][Cc]",
            "(?-m:abc)",
            "[$]",
            r"\$",
            r"\(?=",
            "a{2,3}",
            "a+?",
            "(?:ab)+",
            "(?P<name>a)",
            r"[\]]",
            "[]a]",
            r"[\[]",
            r"[\&&b]",
            "a[b]",
        ],
    )
    def test_portable_patterns_are_accepted(self, pattern: str) -> None:
        assert ir.col("p").matches(pattern).pattern == pattern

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
            (
                r"\012",
                r"an octal escape such as \0",
                r"write a hex escape, such as \x00",
            ),
        ],
    )
    def test_nonportable_escapes_explain_explicit_replacement(
        self, wrapper: str, escape: str, construct: str, advice: str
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
        self, pattern: str, flag: str, advice: str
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
        self,
        pattern: str,
    ) -> None:
        assert ir.col("text").matches(pattern).pattern == pattern

    def test_a_digit_escape_in_a_class_is_an_octal_escape(self) -> None:
        with pytest.raises(ValueError, match=r"uses an octal escape such as \\0"):
            ir.col("text").matches(r"[\1]")

    def test_an_inline_comment_is_refused(self) -> None:
        with pytest.raises(ValueError, match="interpret differently") as excinfo:
            ir.col("text").matches("a(?#note)")
        assert str(excinfo.value) == (
            "pattern 'a(?#note)' uses a comment (?#...), which regex engines interpret "
            "differently; remove it; write the comment beside the pattern"
        )

    @pytest.mark.parametrize(
        ("pattern", "construct", "advice"),
        [
            (
                "^[a[b]]$",
                "a [ inside a character class",
                r"write \[ for the character [",
            ),
            ("[[]", "a [ inside a character class", r"write \[ for the character ["),
            ("[^[]", "a [ inside a character class", r"write \[ for the character ["),
            (
                "[a&&b]",
                "&& inside a character class",
                r"write \&\& for the characters &&",
            ),
            (
                "[a--b]",
                "-- inside a character class",
                r"write \-\- for the characters --",
            ),
            (
                "[a~~b]",
                "~~ inside a character class",
                r"write \~\~ for the characters ~~",
            ),
            (
                "[a||b]",
                "|| inside a character class",
                r"write \|\| for the characters ||",
            ),
        ],
    )
    def test_nested_classes_and_set_operators_are_refused(
        self, pattern: str, construct: str, advice: str
    ) -> None:
        # Rust and Java read [a[b]] as the class [ab]; Python and RE2 read
        # the class {a, [, b} followed by ].
        with pytest.raises(ValueError, match="inside a character class") as excinfo:
            ir.col("text").matches(pattern)

        assert str(excinfo.value) == (
            f"pattern {pattern!r} uses {construct}, which regex engines "
            f"interpret differently; {advice}"
        )

    @pytest.mark.parametrize("pattern", ["^a{,3}$", "^a{,}$", "(a{,3})"])
    def test_a_repetition_with_no_minimum_is_refused(self, pattern: str) -> None:
        with pytest.raises(ValueError, match="interpret differently") as excinfo:
            ir.col("text").matches(pattern)
        assert str(excinfo.value) == (
            f"pattern {pattern!r} uses a repetition with no minimum, such as {{,3}}, "
            "which regex engines interpret differently; write the minimum, such as "
            "{0,3}"
        )


class TestForPython:
    @pytest.mark.parametrize(
        ("pattern", "value", "expected"),
        [
            ("^a$", "a\n", False),
            ("(?m)^a$", "a\nb", True),
            ("(?m)^a$", "a\r", False),
            ("(?m)^a$", "a\u2028", False),
            ("(?m:^a$)", "a\nb", True),
            ("(?m:a$)b$", "ab\n", False),
            ("(?m)(?-m:^a$)", "a\n", False),
            ("(?m)(?-m:a$)|^b$", "b\nc", True),
            ("(?m)(?-m:a$)|^b$", "a\nc", False),
            ("(?m)a$", "a\n", True),
            ("(?m)a$", "a\r\n", False),
            ("a$|(?m:b$)", "b\nc", True),
            ("[$](?m:a$)", "$a\nb", True),
            (r"(?m:a\$)$", "a$\n", False),
            ("[]$]", "$", True),
            ("[^]$]", "a", True),
            ("(?s)^a.b$", "a\nb", True),
        ],
    )
    def test_reference_regex_flags(
        self, pattern: str, value: str, expected: bool
    ) -> None:
        assert (
            reference.evaluate(ir.col("x").matches(pattern), [{"x": value}], 0)
            is expected
        )
