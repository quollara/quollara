"""Tests of .github/scripts/release_notes.py, which the release workflow runs."""

import textwrap
from pathlib import Path
from types import ModuleType

import pytest
from support.scripts import script

_CHANGELOG = textwrap.dedent(
    """\
    # Changelog

    ## 0.2.0 — unreleased

    ### Added

    - Something new.

    ## 0.1.1 — 2027-01-05

    ### Fixed

    - A fix.

    ## 0.1.0 — 2026-12-20

    The first release.
    """
)


def _script() -> ModuleType:
    return script("release_notes")


class TestNotes:
    def test_returns_section_of_dated_version(self) -> None:
        assert _script().notes("v0.1.1", "0.1.1", _CHANGELOG) == (
            "### Fixed\n\n- A fix."
        )

    def test_last_section_runs_to_end(self) -> None:
        assert _script().notes("v0.1.0", "0.1.0", _CHANGELOG) == "The first release."

    def test_tag_naming_another_version_raises(self) -> None:
        module = _script()
        with pytest.raises(
            module.ReleaseError, match=r"the tag v0\.1\.0 does not name version 0\.1\.1"
        ):
            module.notes("v0.1.0", "0.1.1", _CHANGELOG)

    def test_tag_without_v_raises(self) -> None:
        module = _script()
        with pytest.raises(module.ReleaseError, match="does not name version"):
            module.notes("0.1.1", "0.1.1", _CHANGELOG)

    def test_unreleased_heading_raises(self) -> None:
        module = _script()
        with pytest.raises(
            module.ReleaseError, match="says 'unreleased', not the release's date"
        ):
            module.notes("v0.2.0", "0.2.0", _CHANGELOG)

    def test_missing_heading_raises(self) -> None:
        module = _script()
        with pytest.raises(module.ReleaseError, match=r"has no heading for 0\.3\.0$"):
            module.notes("v0.3.0", "0.3.0", _CHANGELOG)

    def test_version_is_matched_whole(self) -> None:
        module = _script()
        with pytest.raises(module.ReleaseError, match=r"has no heading for 0\.1$"):
            module.notes("v0.1", "0.1", _CHANGELOG)


class TestMain:
    @staticmethod
    def _repository(tmp_path: Path, version: str) -> Path:
        (tmp_path / "pyproject.toml").write_text(
            f'[project]\nname = "x"\nversion = "{version}"\n', encoding="utf-8"
        )
        (tmp_path / "CHANGELOG.md").write_text(_CHANGELOG, encoding="utf-8")
        return tmp_path

    def test_prints_notes(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = self._repository(tmp_path, "0.1.1")

        status = _script().main(["v0.1.1", "--root", str(root)])

        assert status == 0
        assert capsys.readouterr().out == "### Fixed\n\n- A fix.\n"

    def test_reports_why_tag_cannot_be_released(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = self._repository(tmp_path, "0.2.0")

        status = _script().main(["v0.2.0", "--root", str(root)])

        printed = capsys.readouterr()
        assert status == 1
        assert printed.out == ""
        assert printed.err.startswith(
            "Cannot release: CHANGELOG.md's heading for 0.2.0"
        )
