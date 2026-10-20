"""The console report: a run result as a table, for terminals, notebooks, and logs."""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import TextIO, assert_never

from rich import box
from rich.console import Console, Group, RenderableType
from rich.style import Style
from rich.table import Table
from rich.text import Text

from quollara.core.result import CheckResult, RunResult, SnapshotInfo, Status
from quollara.report._values import duration, shown, shown_pair

_DEFAULT_WIDTH = 100


def show(
    result: RunResult, *, file: TextIO | None = None, width: int | None = None
) -> None:
    """Prints the console report.

    The report is colored in a terminal, rendered by rich in Jupyter, and
    plain text when written to a file or a pipe. Color follows the usual
    conventions, including the ``NO_COLOR`` and ``FORCE_COLOR`` variables.
    Where links work, the snapshot's source and the exported rows' location
    are links.

    Example::

        qa.report.show(result)

    Args:
        result: The run result to report.
        file: Where to print. Defaults to standard output.
        width: The width in characters. Defaults to the terminal's width, or
            100 when the output is not a terminal.
    """
    console = Console(
        file=file,
        width=width,
        force_jupyter=False if file is not None else None,
        markup=False,
        emoji=False,
        highlight=False,
    )
    if width is None and not (console.is_terminal or console.is_jupyter):
        console.width = _DEFAULT_WIDTH
    console.print(_report(result))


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
    console.print(_report(result))
    return "".join(f"{line.rstrip()}\n" for line in buffer.getvalue().splitlines())


def _report(result: RunResult) -> Group:
    shared_error = _shared_error(result)
    parts: list[RenderableType] = _header(result)
    if shared_error is not None:
        parts.append(Text(shared_error, style=_style(Status.ERROR)))
    if result.checks:
        parts += [Text(), _table(result, row_errors=shared_error is None)]
    return Group(*parts)


def _header(result: RunResult) -> list[RenderableType]:
    status = result.status
    rows = (
        "row count unknown"
        if result.row_count is None
        else _counted(result.row_count, "row")
    )
    facts = [
        f"dataset {result.dataset}",
        rows,
        _checks_summary(result),
        duration(result.duration, places=2),
    ]
    run = [
        f"run {result.run_id}",
        result.runtime,
        result.started_at.isoformat(timespec="seconds"),
        f"quollara {result.quollara_version}",
    ]
    lines: list[RenderableType] = [
        Text.assemble((result.suite, "bold"), ": ", (status.upper(), _style(status))),
        Text(" · ".join(facts)),
    ]
    # What was checked, and where its failures went, sit together.
    if result.snapshot is not None:
        lines.append(_provenance(result.snapshot))
    if result.exported_to is not None:
        lines.append(Text.assemble("failing rows in ", _linked(result.exported_to)))
    lines.append(Text(" · ".join(run), style="dim"))
    return lines


def _provenance(snapshot: SnapshotInfo) -> Text:
    # What was checked, and when: the line users compare with their source.
    facts = []
    if snapshot.modified_at is not None:
        facts.append(f"modified {snapshot.modified_at.isoformat(timespec='seconds')}")
    facts.append(f"taken {snapshot.taken_at.isoformat(timespec='seconds')}")
    if snapshot.sha256 is not None:
        facts.append(f"sha256 {snapshot.sha256[:12]}")
    return Text.assemble(
        "snapshot of ", _linked(snapshot.source), "".join(f" · {f}" for f in facts)
    )


def _linked(location: str) -> Text:
    # A path or URI becomes a link where links work: terminals that support
    # them, and Jupyter. Elsewhere, rich prints the text alone. Locations
    # such as "memory" are not places to open.
    if "://" in location:
        target = location
    elif os.path.isabs(location):
        target = Path(location).as_uri()
    else:
        return Text(location)
    return Text(location, style=Style(link=target))


def _checks_summary(result: RunResult) -> str:
    if not result.checks:
        return "no checks"
    counts = ", ".join(
        _counted(count, "error") if status is Status.ERROR else f"{count} {status}"
        for status, count in result.status_counts.items()
        if count
    )
    return f"{_counted(len(result.checks), 'check')}: {counts}"


def _counted(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _shared_error(result: RunResult) -> str | None:
    # An error every check has, such as an unreadable dataset, is shown once.
    errors = {check.error for check in result.checks}
    return errors.pop() if len(errors) == 1 else None


def _table(result: RunResult, *, row_errors: bool) -> Table:
    # Text wraps in the check column alone; status and numbers keep their
    # width, so the text has room even in an 80-column terminal.
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False)
    table.add_column("Status", no_wrap=True)
    table.add_column("Check", overflow="fold")
    exported = result.exported_to is not None
    numbers = ["Observed", "Expected", "Failing"] + (["Exported"] if exported else [])
    for number in numbers:
        table.add_column(number, justify="right", no_wrap=True, overflow="fold")

    for check in result.checks:
        observed, expected = shown_pair(check.observed, check.expected)
        cells = [
            Text(check.status.upper(), style=_style(check.status)),
            _check_cell(check, row_errors=row_errors),
            Text(observed),
            Text(expected),
            Text(shown(check.failing_count)),
        ]
        if exported:
            cells.append(Text(shown(check.exported_rows)))
        table.add_row(*cells)
    return table


def _check_cell(check: CheckResult, *, row_errors: bool) -> Text:
    # The ID, then what the check declares, then what happened.
    cell = Text.assemble((check.check_id, "bold"), "\n", check.description)
    detail = _detail(check, row_errors=row_errors)
    if detail is not None:
        cell.append("\n")
        cell.append(*detail)
    return cell


def _detail(check: CheckResult, *, row_errors: bool) -> tuple[str, str] | None:
    """Returns the line shown under a check's description, and its style."""
    match check.status:
        case Status.ERROR:
            if row_errors and check.error is not None:
                return check.error, _style(Status.ERROR)
            return None
        case Status.WARNED | Status.FAILED:
            return (check.message, "") if check.message is not None else None
        case Status.PASSED:
            # "0 of 10000 rows are null" adds nothing to a pass. Tolerated
            # failures, and a pass with nothing observed, are worth a line.
            tolerated = check.failing_count is not None and check.failing_count > 0
            if check.message is not None and (tolerated or check.observed is None):
                return check.message, "dim"
            return None
        case _:
            assert_never(check.status)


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
