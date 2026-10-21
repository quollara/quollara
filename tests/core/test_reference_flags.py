"""Regex anchors keep their declared meaning under nested inline flags."""

import pytest

from quollara.core import ir, reference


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
def test_reference_regex_flags(pattern: str, value: str, expected: bool) -> None:
    assert (
        reference.evaluate(ir.col("x").matches(pattern), [{"x": value}], 0) is expected
    )
