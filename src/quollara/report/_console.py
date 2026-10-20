"""The console report: a run result as a table, for terminals, notebooks, and logs."""

from __future__ import annotations

import io
from typing import TextIO, assert_never

from rich import box
from rich.console import Console, Group, RenderableType
from rich.style import Style
from rich.table import Table
from rich.text import Text

from quollara.core.result import RunResult, Status
from quollara.report import _notebook
from quollara.report._html import fragment
from quollara.report._view import DetailKind, ReportView, Row, link_target, view

_DEFAULT_WIDTH = 100


def show(
    result: RunResult, *, file: TextIO | None = None, width: int | None = None
) -> None:
    """Prints the console report, or shows the HTML report in a notebook.

    The report is colored in a terminal, and plain text when written to a
    file or a pipe. Color follows the usual conventions, including the
    ``NO_COLOR`` and ``FORCE_COLOR`` variables. Where links work, the
    snapshot's source and the exported rows' location are links. In a
    notebook, such as Jupyter, it shows the HTML report, as a result alone
    in a cell does, unless ``file`` is given.

    Example::

        qa.report.show(result)

    Args:
        result: The run result to report.
        file: Where to print. Defaults to standard output.
        width: The width in characters. Defaults to the terminal's width, or
            100 when the output is not a terminal.
    """
    if file is None and _notebook.in_notebook():
        # A notebook shows the same report as a result displayed alone.
        _notebook.display_html(fragment(result))
        return
    console = Console(
        file=file,
        width=width,
        force_jupyter=False,
        markup=False,
        emoji=False,
        highlight=False,
    )
    if width is None and not (console.is_terminal or console.is_jupyter):
        console.width = _DEFAULT_WIDTH
    console.print(_report(view(result)))


def to_text(result: RunResult, *, width: int = _DEFAULT_WIDTH) -> str:
    """Returns the console report as plain text, without color codes.

    Example::

        logger.info("%s", qa.report.to_text(result))

    Args:
        result: The run result to report.
        width: The width in characters; longer text wraps.

    Returns:
        The report, one line per row of output.
    """
    buffer = io.StringIO()
    console = Console(
        file=buffer,
        width=width,
        color_system=None,
        force_terminal=False,
        force_jupyter=False,
        markup=False,
        emoji=False,
        highlight=False,
    )
    console.print(_report(view(result)))
    return "".join(f"{line.rstrip()}\n" for line in buffer.getvalue().splitlines())


def _report(page: ReportView) -> Group:
    parts: list[RenderableType] = _header(page)
    if page.shared_error is not None:
        parts.append(Text(page.shared_error, style=_style(Status.ERROR)))
    if page.rows:
        parts += [Text(), _table(page)]
    return Group(*parts)


def _header(page: ReportView) -> list[RenderableType]:
    title = (page.suite, "bold"), ": ", (page.status.upper(), _style(page.status))
    lines: list[RenderableType] = [Text.assemble(*title), Text(" · ".join(page.facts))]
    # What was checked, and where its failures went, sit together.
    if page.snapshot is not None:
        source = _linked(page.snapshot.source)
        facts = "".join(f" · {fact}" for fact in page.snapshot.facts)
        lines.append(Text.assemble("snapshot of ", source, facts))
    if page.exported_to is not None:
        lines.append(Text.assemble("failing rows in ", _linked(page.exported_to)))
    lines.append(Text(" · ".join(page.run), style="dim"))
    return lines


def _linked(location: str) -> Text:
    # A link where links work: terminals that support them, and Jupyter.
    # Elsewhere, rich prints the text alone.
    target = link_target(location)
    if target is None:
        return Text(location)
    return Text(location, style=Style(link=target))


def _table(page: ReportView) -> Table:
    # Text wraps in the check column alone; status and numbers keep their
    # width, so the text has room even in an 80-column terminal.
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False)
    table.add_column("Status", no_wrap=True)
    table.add_column("Check", overflow="fold")
    numbers = ["Observed", "Expected", "Failing"]
    if page.shows_exported:
        numbers.append("Exported")
    for number in numbers:
        table.add_column(number, justify="right", no_wrap=True, overflow="fold")

    for row in page.rows:
        cells = [
            Text(row.status.upper(), style=_style(row.status)),
            _check_cell(row),
            Text(row.observed),
            Text(row.expected),
            Text(row.failing),
        ]
        if page.shows_exported:
            cells.append(Text(row.exported))
        table.add_row(*cells)
    return table


def _check_cell(row: Row) -> Text:
    # The ID, then what the check declares, then what happened.
    cell = Text.assemble((row.check_id, "bold"), "\n", row.description)
    if row.detail is not None:
        cell.append("\n")
        cell.append(row.detail.text, style=_detail_style(row.detail.kind))
    return cell


def _detail_style(kind: DetailKind) -> str:
    match kind:
        case "error":
            return _style(Status.ERROR)
        case "message":
            return ""
        case "note":
            return "dim"
        case _:
            assert_never(kind)


def _style(status: Status) -> str:
    match status:
        case Status.PASSED:
            return "green"
        case Status.WARNED:
            return "yellow"
        case Status.FAILED:
            return "bold red"
        case Status.ERROR:
            return "bold magenta"
        case _:
            assert_never(status)
