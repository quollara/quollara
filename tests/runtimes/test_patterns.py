import re

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from quollara.core import _patterns
from quollara.runtimes._patterns import (
    JAVA,
    POSIX,
    POSTGRESQL,
    RE2_FLAVOUR,
    Any,
    Char,
    End,
    Flavour,
    Group,
    Repeat,
    Sequence,
    Set,
    Start,
    UnsupportedPatternError,
    parse,
)


class PythonFlavour(Flavour):
    """The default rendering, read by Python's re, to compare with the IR's."""

    def code(self, code: int) -> str:
        return f"\\U{code:08X}"

    def end(self, multiline: bool) -> str:
        return r"(?:\Z|(?=\n))" if multiline else r"\Z"


PYTHON = PythonFlavour()

_ATOMS = st.sampled_from(
    [
        "a",
        "b",
        "A",
        "é",
        r"\n",
        r"\r",
        r"\.",
        r"\[",
        r"\\",
        r"\x41",
        r"é",
        r"\U0001F600",
        ".",
        "^",
        "$",
        r"\A",
        "[ab]",
        "[^a]",
        "[a-c]",
        "[]a]",
        "[a-]",
        r"[\n]",
        "[^\\n]",
        "[$^]",
        "[&]",
        "{",
        "}",
        "]",
    ]
)


def _quantified(inner: st.SearchStrategy[str]) -> st.SearchStrategy[str]:
    return st.tuples(
        inner, st.sampled_from(["", "*", "+", "?", "*?", "{2}", "{1,2}", "{0,}"])
    ).map("".join)


_PATTERNS = st.recursive(
    _quantified(_ATOMS),
    lambda inner: st.one_of(
        st.lists(inner, min_size=1, max_size=3).map("".join),
        st.tuples(inner, inner).map("|".join),
        st.tuples(
            st.sampled_from(["(", "(?:", "(?m:", "(?s:", "(?-m:", "(?ms:"]), inner
        )
        .map(lambda t: _quantified(st.just(f"{t[0]}{t[1]})")))
        .flatmap(lambda s: s),
    ),
    max_leaves=6,
)
_TEXTS = st.text(alphabet="abA é\n\r.[{\\😀", max_size=6)


class TestParse:
    def test_reads_flags_into_each_anchor_and_dot(self) -> None:
        assert parse("(?m)^a(?-m:$)(?s:.).") == Sequence(
            (
                Start(True),
                Char(ord("a")),
                Group(End(False)),
                Group(Any(True)),
                Any(False),
            )
        )

    def test_reads_escapes_classes_and_repeats_as_python_does(self) -> None:
        assert parse(r"[]\x41-C-]{2,}?\v\A") == Sequence(
            (
                Repeat(
                    Set(False, ((ord("]"), ord("]")), (0x41, ord("C")), (45, 45))),
                    2,
                    None,
                ),
                Char(0x0B),
                Start(False),
            )
        )

    def test_a_brace_that_is_no_repeat_is_a_character(self) -> None:
        assert parse("a{x}") == Sequence(
            (Char(ord("a")), Char(ord("{")), Char(ord("x")), Char(ord("}")))
        )

    @given(
        prefix=st.sampled_from(["", "(?m)", "(?s)", "(?ms)"]),
        pattern=_PATTERNS,
        texts=st.lists(_TEXTS, max_size=8),
    )
    def test_matches_where_the_ir_does(
        self, prefix: str, pattern: str, texts: list[str]
    ) -> None:
        written = prefix + pattern
        try:
            _patterns.check(written)
        except ValueError:
            assume(False)
        reference = re.compile(_patterns.for_python(written))
        rendered = re.compile(PYTHON.translate(written).text)
        for text in texts:
            assert (reference.search(text) is None) == (
                rendered.search(text) is None
            ), (
                written,
                PYTHON.translate(written).text,
                text,
            )


class TestFlavours:
    @pytest.mark.parametrize(
        ("pattern", "java", "re2", "postgresql", "posix"),
        [
            ("^A$", r"\AA\z", r"\AA\z", "^A$", "^A$"),
            (
                "(?m)^A$",
                r"(?:\A|(?<=\n))A(?:\z|(?=\n))",
                "(?m:^)A(?m:$)",
                r"(?:^|(?<=\n))A(?:$|(?=\n))",
                "^A$",
            ),
            ("a.b", "a[^\\n]b", "a[^\\n]b", "a[^\\n]b", "a.b"),
            ("(?s:.)", "(?:(?s:.))", "(?:(?s:.))", "(?:.)", "((.|\n))"),
            (
                r"\U0001F600é",
                r"\x{1F600}\x{E9}",
                r"\x{1F600}\x{E9}",
                r"\U0001F600\u00E9",
                "😀é",
            ),
            ("(?P<w>a)+?", "(?:a)+", "(?:a)+", "(?:a)+", "(a)+"),
            ("[]a-]", r"[\]a\-]", r"[\]a\-]", r"[\]a\-]", r"[\]a\-]"),
            ("[^^a]", r"[^\^a]", r"[^\^a]", r"[^\^a]", r"[^\^a]"),
            ("a{x}", r"a\{x\}", r"a\{x\}", r"a\{x\}", r"a\{x\}"),
        ],
    )
    def test_each_writes_the_irs_meaning_in_its_syntax(
        self, pattern: str, java: str, re2: str, postgresql: str, posix: str
    ) -> None:
        assert JAVA.translate(pattern).text == java
        assert RE2_FLAVOUR.translate(pattern).text == re2
        assert POSTGRESQL.translate(pattern).text == postgresql
        assert POSIX.translate(pattern).text == posix

    def test_posix_takes_the_m_flag_for_the_whole_pattern(self) -> None:
        assert POSIX.translate("(?m)^a$").multiline
        assert not POSIX.translate("^a$").multiline
        with pytest.raises(UnsupportedPatternError, match="only some of its anchors"):
            POSIX.translate("^a(?m:$)")

    def test_postgresql_repeats_a_part_at_most_255_times(self) -> None:
        assert POSTGRESQL.translate("a{255}").text == "a{255}"
        with pytest.raises(UnsupportedPatternError, match="at most 255 times"):
            POSTGRESQL.translate("a{256}")
