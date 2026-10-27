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
from quollara.report._values import duration, rounding_only, shown, shown_measure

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
        checks_note: Said once above the checks: why they did not run, or an
            error every check has.
        rows: The checks, in suite order.
        failing_rows: What became of the failing rows, shown after the
            checks; None if the run was given no destination for them.
        run: The run's own facts, shown last.
    """

    suite: str
    status: Status
    sections: tuple[Section, ...]
    checks_note: Detail | None
    rows: tuple[Row, ...]
    failing_rows: Section | None
    run: Section


def view(result: RunResult) -> ReportView:
    """Returns what every report shows for a run."""
    checks_note = _checks_note(result)
    row_errors = checks_note is None or checks_note.kind != "error"
    rows = (
        _row(check, row_errors=row_errors, read=result.row_count)
        for check in result.checks
    )
    return ReportView(
        suite=result.suite,
        status=result.status,
        sections=(_summary(result), _data(result)),
        checks_note=checks_note,
        rows=tuple(rows),
        failing_rows=_failing_rows(result),
        run=_run(result),
    )


def status_label(status: Status) -> str:
    """Returns a status as reports show it, such as ``"NOT RUN"``."""
    return status.value.replace("_", " ").upper()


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
    fields = (Field("Checks", _checks_summary(result)), Field("Rows read", rows))
    return Section("Summary", fields)


def _data(result: RunResult) -> Section:
    fields = [Field("Dataset", result.dataset)]
    if result.where is not None:
        fields.append(Field("Rows", f"where {result.where}"))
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
        fields.extend(
            Field("Warning", f"{name} was read as text: {reason}")
            for name, reason in snapshot.unreadable_columns.items()
        )
    if result.read_error is not None:
        fields.append(Field("Error", result.read_error))
    return Section("Data", tuple(fields))


def _failing_rows(result: RunResult) -> Section | None:
    outcome = result.failing_rows
    if outcome is None:
        return None
    fields: tuple[Field, ...]
    if outcome.rows is not None:
        fields = (
            Field("Saved to", outcome.location, "location"),
            Field("Rows saved", str(outcome.rows)),
            *(
                Field("Warning", f"{name} was not saved: {reason}")
                for name, reason in outcome.left_out.items()
            ),
        )
    elif outcome.error is not None:
        fields = (Field("Error", outcome.error),)
    else:
        cause = _not_run_cause(result)
        fields = (Field("Not saved", f"{cause}; {outcome.location} is unchanged"),)
    return Section("Failing rows", fields)


def _run(result: RunResult) -> Section:
    fields = [
        Field("Run ID", result.run_id),
        Field("Started at", _moment(result.started_at)),
        Field("Duration", duration(result.duration, places=2)),
        Field("Runtime", result.runtime),
    ]
    if result.runtime_error is not None:
        fields.append(Field("Error", result.runtime_error))
    fields.append(Field("Quollara version", result.quollara_version))
    return Section("Run", tuple(fields))


def _moment(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _checks_summary(result: RunResult) -> str:
    # Every outcome, zeros included, in the same order in every report, so a
    # reader sees at a glance that nothing errored. Checks that did not run
    # are counted only when there are some: a run-level error, shown in its
    # own section, is always why.
    if not result.checks:
        return "none"
    counts = result.status_counts
    parts = [
        f"{counts[Status.PASSED]} passed",
        f"{counts[Status.WARNED]} warned",
        f"{counts[Status.FAILED]} failed",
        _counted(counts[Status.ERROR], "error"),
    ]
    if counts[Status.NOT_RUN]:
        parts.append(f"{counts[Status.NOT_RUN]} not run")
    return f"{', '.join(parts)} ({_counted(len(result.checks), 'check')})"


def _counted(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _checks_note(result: RunResult) -> Detail | None:
    if any(check.status is Status.NOT_RUN for check in result.checks):
        return Detail(f"Not run: {_not_run_cause(result)}.", "message")
    # An error every check has is shown once.
    errors = {check.error for check in result.checks}
    shared = errors.pop() if len(errors) == 1 else None
    return Detail(shared, "error") if shared is not None else None


def _not_run_cause(result: RunResult) -> str:
    if result.read_error is not None:
        return "the data could not be read (see Data)"
    return "the runtime failed (see Run)"


def _row(check: CheckResult, *, row_errors: bool, read: int | None) -> Row:
    observed, required = shown_measure(check.observed, check.unit, check.required)
    details = (
        _detail(check, row_errors=row_errors),
        _skipped_note(check),
        _applies_note(check, read),
        _export_note(check),
        _rounding_note(check),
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


def _rounding_note(check: CheckResult) -> Detail | None:
    if check.status not in (Status.FAILED, Status.WARNED) or not rounding_only(
        check.observed, check.unit, check.required
    ):
        return None
    return Detail(
        "Differs from the required value only after the 15th digit, which "
        "floating-point rounding can change. To allow for rounding, give "
        "the check a tolerance.",
        "note",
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
        case Status.NOT_RUN:
            return None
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
