"""What a report shows, decided once for every format.

Renderers lay out a :class:`ReportView` and decide nothing about content, so
the console, text, and HTML reports always show the same facts, under
the same labels, in the same order.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, assert_never

from quollara.core.result import CheckResult, RunResult, Status
from quollara.report._values import duration, shown, shown_measure

type DetailKind = Literal["error", "message", "note"]
"""Why a detail line is shown: an error, a problem found, or a note."""


@dataclass(frozen=True)
class Detail:
    """The line under a check's description."""

    text: str
    kind: DetailKind


@dataclass(frozen=True)
class Row:
    """One check, as every report shows it."""

    status: Status
    check_id: str
    description: str
    details: tuple[Detail, ...]
    observed: str
    required: str
    failing: str


type FieldKind = Literal["text", "location"]
"""How a field's value is shown: as text, or as a place renderers may link."""


@dataclass(frozen=True)
class Field:
    """One fact, with the label that says what it is."""

    label: str
    value: str
    kind: FieldKind = "text"


@dataclass(frozen=True)
class Section:
    """A titled group of facts, read top to bottom."""

    title: str
    fields: tuple[Field, ...]


@dataclass(frozen=True)
class ReportView:
    """Everything a report shows, formatted, in order.

    Attributes:
        suite: The suite's name, shown with ``status`` as the headline.
        status: The run's status.
        sections: Labeled facts shown under the headline: the summary, then
            the data checked.
        shared_error: An error every check has, shown once.
        rows: The checks, in suite order.
        run: The run's own facts, shown last.
    """

    suite: str
    status: Status
    sections: tuple[Section, ...]
    shared_error: str | None
    rows: tuple[Row, ...]
    run: Section


def view(result: RunResult) -> ReportView:
    """Returns what every report shows for a run."""
    shared_error = _shared_error(result)
    rows = (
        _row(check, row_errors=shared_error is None, read=result.row_count)
        for check in result.checks
    )
    return ReportView(
        suite=result.suite,
        status=result.status,
        sections=(_summary(result), _data(result)),
        shared_error=shared_error,
        rows=tuple(rows),
        run=_run(result),
    )


def link_target(location: str) -> str | None:
    """Returns the URI a location can link to, or None if it is not a place.

    A local absolute path becomes a ``file://`` URI, a URI is kept, and other
    text, such as ``"memory"``, has no target. Renderers decide which schemes
    they make links of.
    """
    if "://" in location:
        return location
    if os.path.isabs(location):
        return Path(location).as_uri()
    return None


def _summary(result: RunResult) -> Section:
    rows = "unknown" if result.row_count is None else str(result.row_count)
    fields = [Field("Checks", _checks_summary(result)), Field("Rows read", rows)]
    if result.exported_to is not None:
        fields.append(Field("Failing rows saved to", result.exported_to, "location"))
    if result.execution_error is not None:
        fields.append(Field("Execution error", result.execution_error))
    if result.export_error is not None:
        fields.append(Field("Export error", result.export_error))
    return Section("Summary", tuple(fields))


def _data(result: RunResult) -> Section:
    fields = [Field("Dataset", result.dataset)]
    if (snapshot := result.snapshot) is not None:
        fields.append(Field("Source", snapshot.source, "location"))
        if snapshot.modified_at is not None:
            fields.append(Field("Modified at", _moment(snapshot.modified_at)))
        fields.append(Field("Read at", _moment(snapshot.taken_at)))
        if snapshot.sha256 is not None:
            fields.append(Field("SHA-256", snapshot.sha256))
        fields.extend(
            Field(f"Source {key}", value) for key, value in snapshot.details.items()
        )
    return Section("Data", tuple(fields))


def _run(result: RunResult) -> Section:
    return Section(
        "Run",
        (
            Field("Run ID", result.run_id),
            Field("Started at", _moment(result.started_at)),
            Field("Duration", duration(result.duration, places=2)),
            Field("Runtime", result.runtime),
            Field("Quollara version", result.quollara_version),
        ),
    )


def _moment(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _checks_summary(result: RunResult) -> str:
    # Every status, zeros included, in the same order in every report, so a
    # reader sees at a glance that nothing errored.
    if not result.checks:
        return "none"
    counts = ", ".join(
        _counted(count, "error") if status is Status.ERROR else f"{count} {status}"
        for status, count in result.status_counts.items()
    )
    return f"{counts} ({_counted(len(result.checks), 'check')})"


def _counted(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _shared_error(result: RunResult) -> str | None:
    # An error every check has, such as an unreadable dataset, is shown once.
    errors = {check.error for check in result.checks}
    return errors.pop() if len(errors) == 1 else None


def _row(check: CheckResult, *, row_errors: bool, read: int | None) -> Row:
    observed, required = shown_measure(check.observed, check.unit, check.required)
    details = (
        _detail(check, row_errors=row_errors),
        _skipped_note(check),
        _applies_note(check, read),
        _export_note(check),
    )
    return Row(
        status=check.status,
        check_id=check.check_id,
        description=check.description,
        details=tuple(detail for detail in details if detail is not None),
        observed=observed,
        required=required,
        failing=shown(check.failing_count),
    )


def _skipped_note(check: CheckResult) -> Detail | None:
    # Rows a check left out because a value was missing neither passed nor
    # failed; said for every status, since a pass over them is not a pass.
    if not check.skipped or check.status is Status.ERROR:
        return None
    rows = _counted(check.skipped, "row")
    return Detail(
        f"{rows} skipped: {_either(check.missing_columns)} is missing", "note"
    )


def _applies_note(check: CheckResult, read: int | None) -> Detail | None:
    # A check with where= judged a subset; say which share of the data.
    if check.applies_to is None or read is None or check.status is Status.ERROR:
        return None
    rows = "row" if read == 1 else "rows"
    return Detail(f"applies to {check.applies_to} of {read} {rows}", "note")


def _either(columns: tuple[str, ...]) -> str:
    if len(columns) <= 1:
        return "".join(columns)
    return f"{', '.join(columns[:-1])} or {columns[-1]}"


def _export_note(check: CheckResult) -> Detail | None:
    # Every failing row is usually exported, so this is said only when a
    # limit kept fewer, and the saved rows are not all of them.
    exported, failing = check.exported_rows, check.failing_count
    if exported is None or failing is None or exported >= failing:
        return None
    return Detail(f"{exported} of {failing} failing rows exported", "note")


def _detail(check: CheckResult, *, row_errors: bool) -> Detail | None:
    match check.status:
        case Status.ERROR:
            if row_errors and check.error is not None:
                return Detail(check.error, "error")
            return None
        case Status.WARNED | Status.FAILED:
            if check.message is not None:
                return Detail(check.message, "message")
            return None
        case Status.PASSED:
            # "0 of 10000 rows are missing x" adds nothing to a pass. Tolerated
            # failures, and a pass with nothing observed, are worth a line.
            tolerated = check.failing_count is not None and check.failing_count > 0
            if check.message is not None and (tolerated or check.observed is None):
                return Detail(check.message, "note")
            return None
        case _:
            assert_never(check.status)
