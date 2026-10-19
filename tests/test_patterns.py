"""Patterns, checked through the real runtime on example values."""

import pytest

import quollara as qa


def non_matching(pattern: str, values: list[str]) -> list[str | None]:
    failures = qa.export.Memory()
    rule = qa.rules.Matches("v", pattern)
    suite = qa.Suite(
        "patterns", dataset=qa.sources.InMemory({"v": values}), checks=[rule]
    )

    result = qa.run(suite, failing_rows=failures)

    assert result.check(rule).error is None
    return failures.for_check(rule).column("v").to_pylist()


@pytest.mark.parametrize(
    ("pattern", "accepted", "rejected"),
    [
        pytest.param(
            qa.patterns.NANP_PHONE,
            [
                "4166650062",
                "416-665-0062",
                "416.665.0062",
                "(416) 665-0062",
                "+1 416 665 0062",
                "1-416-665-0062",
            ],
            [
                "416665006",
                "41666500621",
                "0166650062",
                "4161650062",
                "CELL",
                "416 665 006٢",
            ],
            id="nanp_phone",
        ),
        pytest.param(
            qa.patterns.CA_POSTAL_CODE,
            ["M5A 3K8", "M5A3K8", "L0C 1A0", "K1A 0B1"],
            ["L0C", "D1A 1A1", "m5a 3k8", "M5A  3K8", "W1A 1A1", "M5A 3K8\n"],
            id="ca_postal_code",
        ),
    ],
)
def test_pattern_accepts_and_rejects_examples(
    pattern: str, accepted: list[str], rejected: list[str]
) -> None:
    assert non_matching(pattern, accepted + rejected) == rejected
