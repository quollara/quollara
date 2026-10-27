import pytest

from quollara.runtimes._sql.patterns import java_pattern


class TestJavaPattern:
    @pytest.mark.parametrize(
        ("pattern", "expected"),
        [
            # Anchors match only at the ends, never before a final newline.
            ("^A$", r"\AA\z"),
            # Under the multiline flag, they also match next to a newline.
            ("(?m)^A$", r"(?m)(?:\A|(?<=\n))A(?:\z|(?=\n))"),
            # A scoped flag ends with its group.
            ("(?m:^A)$", r"(?m:(?:\A|(?<=\n))A)\z"),
            # Inside a character class, ^ and $ are characters.
            ("[$^]", "[$^]"),
            ("[^]a]", "[^]a]"),
            (r"\$", r"\$"),
            # Group names matter only to backreferences, which Java names
            # under different rules.
            ("(?P<word>a)b", "(?:a)b"),
            (r"\U0001F600", r"\x{0001F600}"),
            (r"\v", r"\x0b"),
        ],
    )
    def test_rewrites_what_java_reads_differently(
        self, pattern: str, expected: str
    ) -> None:
        assert java_pattern(pattern, unix_lines=False) == expected

    def test_unix_lines_makes_only_newlines_end_lines(self) -> None:
        assert java_pattern("^A$", unix_lines=True) == r"(?d)\AA\z"
