"""The console report: a run result as a table, for terminals, notebooks, and logs."""

from __future__ import annotations

import io
import re
from typing import TextIO, assert_never

from rich import box
from rich.console import (
    Console,
    ConsoleOptions,
    Group,
    RenderableType,
    RenderResult,
)
from rich.measure import Measurement
from rich.padding import Padding
from rich.style import Style
from rich.table import Table
from rich.text import Text

from quollara.core.record import RecordInput
from quollara.core.result import Status
from quollara.report import _notebook
from quollara.report._html import fragment
from quollara.report._view import (
    DetailKind,
    Field,
    ReportView,
    Row,
    Section,
    link_target,
    status_label,
    view,
)

_DEFAULT_WIDTH = 100


def show(
    result: RecordInput, *, file: TextIO | None = None, width: int | None = None
) -> None:
    """Prints the console report, or shows the HTML report in a notebook.

    The report is colored in a terminal. Written to a log, a file, or a pipe,
    it is plain text, exactly what ``to_text`` returns, with no padding
    at the ends of lines. Color follows the usual conventions, including the
    ``NO_COLOR`` and ``FORCE_COLOR`` variables. Where links work, the
    snapshot's source and the saved rows' location are links. In a
    notebook, such as Jupyter, it shows the HTML report, as a result alone
    in a cell does, unless ``file`` is given.

    Example:
        ```python
        qa.report.show(result)
        ```

    Args:
        result: A live result or decoded run-record document.
        file: Where to print. Defaults to standard output.
        width: The width in characters. Defaults to the terminal's width, or
            100 when the output is not a terminal.

    Raises:
        ValueError: If a saved document is malformed or of another version.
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
    if not (console.is_terminal or console.is_jupyter):
        # A log, a file, or a pipe gets plain text. Rich pads table lines to
        # the full width, which logs would keep as trailing spaces.
        console.file.write(to_text(result, width=width or _DEFAULT_WIDTH))
        return
    console.print(_report(view(result)))


def to_text(result: RecordInput, *, width: int = _DEFAULT_WIDTH) -> str:
    """Returns the console report as plain text, without color codes.

    Example:
        ```python
        logger.info("%s", qa.report.to_text(result))
        ```

    Args:
        result: A live result or decoded run-record document.
        width: The width in characters; longer text wraps.

    Returns:
        The report, one line per row of output.

    Raises:
        ValueError: If a saved document is malformed or of another version.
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
    # Read top to bottom: the headline, labeled facts, the checks, the run.
    status = status_label(page.status)
    headline = (page.suite, "bold"), ": ", (status, _style(page.status))
    sections = (*page.sections, page.run)
    label_width = max(len(field.label) for s in sections for field in s.fields)
    parts: list[RenderableType] = [Text.assemble(*headline)]
    for section in page.sections:
        parts += [Text(), *_section(section, label_width)]
    if page.rows:
        parts += [Text(), Text("Checks", style="bold")]
        if (note := page.checks_note) is not None:
            parts.append(Text(note.text, style=_detail_style(note.kind)))
        parts.append(_table(page))
    parts += [Text(), *_section(page.run, label_width)]
    return Group(*parts)


def _section(section: Section, label_width: int) -> list[RenderableType]:
    # Labels share one width across sections, so every value starts in the
    # same column.
    fields = Table.grid(padding=(0, 2))
    fields.add_column(width=label_width, no_wrap=True)
    fields.add_column(overflow="fold")
    for field in section.fields:
        fields.add_row(Text(field.label), _value(field))
    return [Text(section.title, style="bold"), Padding(fields, (0, 0, 0, 2))]


def _value(field: Field) -> Text:
    match field.kind:
        case "location":
            return _linked(field.value)
        case "text":
            return Text(field.value)
        case _:
            assert_never(field.kind)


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
    for number in ("Observed", "Required", "Failing"):
        table.add_column(number, justify="right", no_wrap=True, overflow="fold")

    for row in page.rows:
        cells: list[RenderableType] = [
            Text(status_label(row.status), style=_style(row.status)),
            _check_cell(row),
            Text(row.observed),
            Text(row.required),
            Text(row.failing),
        ]
        table.add_row(*cells)
    return table


def _check_cell(row: Row) -> _CheckCell:
    return _CheckCell(row)


# An ID breaks after these, never inside a column's name.
_ID_PIECES = re.compile(r"[^:,]+[:,]?|[:,]")


class _CheckCell:
    """A check's cell: its ID, then what it declares, then what happened.

    rich wraps text only at spaces, and would cut an ID such as
    ``sum_equals:fare_amount,extra,...`` wherever the column ends. The cell
    breaks the ID after a ``:`` or ``,`` to fit the column it is drawn in,
    and cuts only a piece longer than the whole column.
    """

    def __init__(self, row: Row) -> None:
        self._row = row

    def __rich_measure__(
        self, console: Console, options: ConsoleOptions
    ) -> Measurement:
        return Measurement.get(console, options, self._text(None))

    def __rich_console__(
        self, console: Console, options: ConsoleOptions
    ) -> RenderResult:
        yield self._text(options.max_width)

    def _text(self, width: int | None) -> Text:
        check_id = self._row.check_id
        if width is not None:
            check_id = "\n".join(_fitted(_ID_PIECES.findall(check_id), width))
        cell = Text.assemble((check_id, "bold"), "\n", self._row.description)
        for detail in self._row.details:
            cell.append("\n")
            cell.append(detail.text, style=_detail_style(detail.kind))
        return cell


def _fitted(pieces: list[str], width: int) -> list[str]:
    """Joins pieces into as few lines as fit the width, in order."""
    lines = [""]
    for piece in pieces:
        if lines[-1] and len(lines[-1]) + len(piece) > width:
            lines.append("")
        lines[-1] += piece
    return lines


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
        case Status.NOT_RUN:
            return "dim"
        case Status.FAILED:
            return "bold red"
        case Status.ERROR:
            return "bold magenta"
        case _:
            assert_never(status)
