import re
from pathlib import Path

import pytest

import quollara
from quollara.core.reasons import (
    CATALOGUE,
    MISMATCHES,
    STEPS,
    STOPPED_BY,
    check_code,
    reason,
)

_SOURCE = Path(quollara.__file__).parent

# Where the code gives a reason: an error's reason=, a Finding, the folder's
# reasons for nothing there, and the run's fallbacks.
_GIVEN = (
    re.compile(r'reason="([a-z0-9_]+)"'),
    re.compile(r'Finding\(\s*"([a-z0-9_]+)"'),
    re.compile(r'return "([a-z0-9_]+)", f"'),
    re.compile(r'given or "([a-z0-9_]+)"'),
    re.compile(r'"(?:file|folder|table)": "([a-z0-9_]+)"'),
)


def _given_in_source() -> set[str]:
    codes: set[str] = set()
    for path in _SOURCE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in _GIVEN:
            codes |= set(pattern.findall(text))
    return codes


class TestCatalogue:
    def test_holds_every_code_the_source_gives_and_no_other(self) -> None:
        assert _given_in_source() == {entry.code for entry in CATALOGUE}

    def test_codes_are_unique_and_follow_the_steps(self) -> None:
        codes = [entry.code for entry in CATALOGUE]

        assert len(codes) == len(set(codes))
        assert {entry.step for entry in CATALOGUE} == set(STEPS)
        # Listed in the order the steps are decided.
        order = [STEPS.index(entry.step) for entry in CATALOGUE]
        assert order == sorted(order)

    def test_every_code_is_written_as_a_code_and_means_something(self) -> None:
        for entry in CATALOGUE:
            assert check_code(entry.code) == entry.code
            assert entry.meaning
            assert all(re.fullmatch(r"[a-z_]+", key) for key in entry.details)


def _documented() -> list[tuple[str, ...]]:
    """Each row of the docs page's tables: a code or kind, then its words."""
    page = (_SOURCE.parents[1] / "docs" / "reasons.md").read_text(encoding="utf-8")
    rows = []
    for line in page.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if line.startswith("| `"):
            rows.append(tuple(cells))
    return rows


class TestDocsPage:
    def test_lists_every_code_with_its_meaning_and_details(self) -> None:
        codes = [row for row in _documented() if len(row) == 3]

        assert codes == [
            (
                f"`{entry.code}`",
                entry.meaning,
                ", ".join(f"`{key}`" for key in entry.details),
            )
            for entry in CATALOGUE
        ]

    def test_lists_every_mismatch_kind_with_its_meaning(self) -> None:
        kinds = [row for row in _documented() if len(row) == 2]

        assert kinds == [(f"`{entry.kind}`", entry.meaning) for entry in MISMATCHES]


class TestMismatches:
    def test_holds_every_kind_the_schema_gives_and_no_other(self) -> None:
        text = (_SOURCE / "core" / "delivery.py").read_text(encoding="utf-8")
        given = set(re.findall(r'SchemaMismatch\(\s*"([a-z_]+)"', text))

        assert given == {entry.kind for entry in MISMATCHES}

    def test_kinds_are_codes_that_no_reason_already_uses(self) -> None:
        kinds = [entry.kind for entry in MISMATCHES]

        assert len(kinds) == len(set(kinds))
        assert all(check_code(kind) == kind for kind in kinds)
        assert not set(kinds) & {entry.code for entry in CATALOGUE}
        assert all(entry.meaning for entry in MISMATCHES)


class TestStoppedBy:
    def test_is_a_step_of_the_delivery_or_the_run(self) -> None:
        assert (*STEPS, "run") == STOPPED_BY


class TestReason:
    def test_finds_a_code_in_the_catalogue(self) -> None:
        entry = reason("csv_rows_uneven")

        assert entry.step == "readable"
        assert entry.details == ("rows", "first_row", "fields", "expected_fields")

    def test_refuses_a_code_it_does_not_hold(self) -> None:
        with pytest.raises(KeyError):
            reason("file_lost")


class TestCheckCode:
    @pytest.mark.parametrize("code", ["file_missing", "zip_member_ambiguous", "a1_b2"])
    def test_accepts_a_subject_and_a_state(self, code: str) -> None:
        assert check_code(code) == code

    @pytest.mark.parametrize(
        "code", ["missing", "File_missing", "file-missing", "_file_missing", ""]
    )
    def test_refuses_anything_else(self, code: str) -> None:
        with pytest.raises(ValueError, match="snake_case"):
            check_code(code)

    def test_refuses_what_is_not_text(self) -> None:
        with pytest.raises(TypeError, match="is text"):
            check_code(3)
