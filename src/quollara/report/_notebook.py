"""Showing run results in notebooks and the IPython shell.

IPython is never imported here unless it is already running, so outside a
notebook Quollara neither needs nor loads it.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable
from typing import Any

from rich.console import Console

from quollara.core.result import RunResult


def register_display(
    html: Callable[[RunResult], str], text: Callable[[RunResult], str]
) -> None:
    """Teaches IPython to display run results, if Quollara runs inside it.

    A result alone in a notebook cell then shows the HTML report, and the
    IPython shell shows the text report. This uses IPython's formatter
    registry, so results need no display methods of their own. Outside
    IPython, nothing happens.

    Args:
        html: Renders a result as an HTML fragment.
        text: Renders a result as plain text.
    """
    ipython = sys.modules.get("IPython")
    shell = ipython.get_ipython() if ipython is not None else None
    if shell is None:
        return

    def pretty(result: RunResult, printer: Any, cycle: bool) -> None:
        printer.text(text(result).rstrip("\n"))

    formatters = shell.display_formatter.formatters
    formatters["text/html"].for_type(RunResult, html)
    formatters["text/plain"].for_type(RunResult, pretty)


def in_notebook() -> bool:
    """Reports whether the code runs in a notebook, such as Jupyter."""
    return Console().is_jupyter


def display_html(markup: str) -> None:
    """Displays HTML in the notebook the code runs in."""
    display = importlib.import_module("IPython.display")
    display.display(display.HTML(markup))
