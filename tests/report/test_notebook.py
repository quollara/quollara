import importlib
import io
import subprocess
import sys
import types
from collections.abc import Callable
from typing import Any

import pytest

import quollara.report
from quollara.core.result import RunResult

from .results import check, run_result

RESULT = run_result(check())


class FakeFormatter:
    """IPython's formatter registry for one MIME type."""

    def __init__(self) -> None:
        self.functions: dict[type, Callable[..., Any]] = {}

    def for_type(self, cls: type, function: Callable[..., Any]) -> None:
        self.functions[cls] = function


class FakeShell:
    """The parts of an IPython shell that display formatters use."""

    def __init__(self) -> None:
        self.display_formatter = types.SimpleNamespace(
            formatters={"text/html": FakeFormatter(), "text/plain": FakeFormatter()}
        )


class FakePrinter:
    """IPython's pretty printer, as text/plain formatters receive it."""

    def __init__(self) -> None:
        self.written: list[str] = []

    def text(self, value: str) -> None:
        self.written.append(value)


@pytest.fixture
def shell(monkeypatch: pytest.MonkeyPatch) -> FakeShell:
    """Quollara's report package, imported inside an IPython shell."""
    fake = FakeShell()
    ipython = types.ModuleType("IPython")
    ipython.get_ipython = lambda: fake  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "IPython", ipython)
    importlib.reload(quollara.report)
    return fake


def test_a_result_alone_in_a_notebook_cell_shows_the_html_report(
    shell: FakeShell,
) -> None:
    html = shell.display_formatter.formatters["text/html"].functions[RunResult]

    shown = html(RESULT)

    assert '<div class="quollara-report">' in shown
    assert shown.startswith("<style>")
    assert "not_null:order_id" in shown


def test_the_ipython_shell_shows_the_text_report(shell: FakeShell) -> None:
    pretty = shell.display_formatter.formatters["text/plain"].functions[RunResult]
    printer = FakePrinter()

    pretty(RESULT, printer, False)

    assert printer.written == [quollara.report.to_text(RESULT).rstrip("\n")]


def test_outside_ipython_nothing_is_registered_or_imported() -> None:
    probe = "import sys, quollara; print('IPython' in sys.modules)"

    output = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )

    assert output.stdout.strip() == "False"


@pytest.fixture
def notebook(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A notebook session: what show() displays there is collected."""
    displayed: list[str] = []
    display = types.ModuleType("IPython.display")
    display.HTML = lambda markup: markup  # type: ignore[attr-defined]
    display.display = displayed.append  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "IPython.display", display)
    monkeypatch.setattr(
        "quollara.report._notebook.in_notebook", lambda: True, raising=True
    )
    return displayed


def test_show_in_a_notebook_displays_the_html_report(
    notebook: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    quollara.report.show(RESULT)

    assert len(notebook) == 1
    assert '<div class="quollara-report">' in notebook[0]
    assert capsys.readouterr().out == ""


def test_show_to_a_file_writes_text_even_in_a_notebook(notebook: list[str]) -> None:
    file = io.StringIO()

    quollara.report.show(RESULT, file=file)

    assert notebook == []
    assert "not_null:order_id" in file.getvalue()


def test_results_from_a_run_render_the_same_html_everywhere(shell: FakeShell) -> None:
    html = shell.display_formatter.formatters["text/html"].functions[RunResult]
    result: RunResult = run_result(check(), check("unique:order_id"))

    shown = html(result)

    assert quollara.report.to_html(result).count("<tr class=") == shown.count(
        "<tr class="
    )
