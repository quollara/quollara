"""Tests of .github/scripts/smoke_test.py, which the release workflow runs."""

from importlib.metadata import version
from types import ModuleType

import pytest
from support.scripts import script


def _script() -> ModuleType:
    return script("smoke_test")


class TestProblems:
    def test_installed_package_has_none(self) -> None:
        assert _script().problems(version("quollara")) == []

    def test_other_version_is_a_problem(self) -> None:
        installed = version("quollara")

        found = _script().problems("9.9.9")

        assert found == [
            f"quollara.__version__ is {installed}, not 9.9.9",
            f"the run records version {installed}",
        ]


class TestMain:
    def test_working_package_exits_zero(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _script().main([version("quollara")]) == 0
        assert capsys.readouterr().err == ""

    def test_problem_exits_one_and_is_printed(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _script().main(["9.9.9"]) == 1
        assert "not 9.9.9" in capsys.readouterr().err
