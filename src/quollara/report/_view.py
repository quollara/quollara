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

from quollara.core.record import RecordInput, as_result
from quollara.core.result import (
    CheckResult,
    Consistency,
    DeliveryStep,
    ErrorInfo,
    RunResult,
    SourceFile,
    Status,
    Step,
)
from quollara.report._values import (
    duration,
    rounding_only,
    shown,
    shown_measure,
    shown_version,
)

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
        sections: Labeled facts shown under the headline: the summary, the
            delivery if the suite has one, then the data checked.
        checks_note: Said once above the checks: why they did not run, or an
            error every check has.
        rows: The checks, in suite order.
        run: The run's own facts, shown last.
    """

    suite: str
    status: Status
    sections: tuple[Section, ...]
    checks_note: Detail | None
    rows: tuple[Row, ...]
    run: Section


def view(result: RecordInput) -> ReportView:
    """Returns what every report shows for a run, or for a saved document.

    Raises:
        ValueError: If a saved document is not a valid run record.
    """
    result = as_result(result)
    checks_note = _checks_note(result)
    row_errors = checks_note is None or checks_note.kind != "error"
    rows = (
        _row(check, row_errors=row_errors, read=result.row_count, valid=_valid(result))
        for check in result.checks
    )
    return ReportView(
        suite=result.suite,
        status=result.status,
        sections=(_summary(result), *_delivery(result), _data(result)),
        checks_note=checks_note,
        rows=tuple(rows),
        run=_run(result),
    )


def status_label(status: Status) -> str:
    """Returns a status as reports show it, such as ``"NOT RUN"``."""
    return status.value.replace("_", " ").upper()


def link_target(location: str) -> str | None:
    """Returns the URI a location can link to, or None if it is not a place.

    A local absolute path becomes a ``file://`` URI, a URI is kept, and other
    text, such as ``"in-memory dict"``, has no target. Renderers decide which schemes
    they make links of.
    """
    if "://" in location:
        return location
    if os.path.isabs(location):
        return Path(location).as_uri()
    return None


def _summary(result: RunResult) -> Section:
    rows = "unknown" if result.row_count is None else str(result.row_count)
    fields = [Field("Checks", _checks_summary(result))]
    if (delivery := result.delivery) is not None:
        # Why it failed is said once, in the Delivery section.
        fields.append(Field("Delivery", status_label(delivery.status)))
    fields += [
        Field("Rows read", rows),
        Field("Suite version", shown_version(result.suite_version)),
    ]
    return Section("Summary", tuple(fields))


_SHOWN_FILES = 5


def _delivery(result: RunResult) -> tuple[Section, ...]:
    """The delivery, one fact per line: each step's status, then its facts."""
    delivery = result.delivery
    if delivery is None:
        return ()
    files = () if result.source is None else result.source.files
    fields = [
        Field("Expected", delivery.availability.statement),
        Field("Looked at", _moment(delivery.looked_at)),
        *_step("Availability", delivery.availability),
    ]
    for item in files[:_SHOWN_FILES]:
        fields += _file(item)
    if len(files) > _SHOWN_FILES:
        more = len(files) - _SHOWN_FILES
        fields.append(Field("File", f"and {_counted(more, 'more file')}"))
    fields += _step("Readable", delivery.readable)
    if (schema := delivery.expected_schema) is not None:
        found = [Field("Mismatch", m.message) for m in delivery.schema_mismatches]
        fields += _step("Expected schema", schema, found)
    rows = delivery.rows
    counted = []
    if rows.status is not Status.NOT_RUN and delivery.observed_rows is not None:
        least = delivery.definition.min_rows
        counted = [
            Field("Rows held", str(delivery.observed_rows)),
            Field("Rows expected", f"at least {least}"),
        ]
    fields += _step("Rows", rows, counted)
    version = shown_version(delivery.definition.version)
    fields.append(Field("Delivery version", version))
    return (Section("Delivery", tuple(fields)),)


def _step(
    label: str, step: DeliveryStep, found: list[Field] | None = None
) -> list[Field]:
    """A step's status alone, then why it failed, then what was found.

    ``found`` replaces the step's message when the record holds its facts
    one by one, as a schema's mismatches; a step not decided shows only
    its status, since the step that stopped it is shown above.
    """
    fields = [Field(label, status_label(step.status))]
    if step.reason is not None:
        fields.append(Field("Reason", step.reason))
    if found is not None:
        fields += found
    elif step.status is Status.FAILED and step.message is not None:
        fields.append(Field("Found", step.message))
    return fields


def _file(item: SourceFile) -> list[Field]:
    """A file the run found, one fact per line."""
    fields = [Field("File", item.location, "location")]
    if item.size is not None:
        fields.append(Field("Size", _counted(item.size, "byte")))
    if item.modified_at is not None:
        fields.append(Field("Modified at", _moment(item.modified_at)))
    if item.sha256 is not None:
        fields.append(Field("SHA-256", item.sha256))
    return fields


def _data(result: RunResult) -> Section:
    fields = [Field("Dataset", result.dataset)]
    if result.where is not None:
        fields.append(Field("Rows", f"where {result.where}"))
    # A source only looked at, for a delivery, is shown in its section.
    if (snapshot := result.source) is not None and snapshot.taken_at is not None:
        fields.append(Field("Source", snapshot.name, "location"))
        fields.append(Field("Source kind", snapshot.kind.value.replace("_", " ")))
        as_of = _moment(snapshot.data_as_of) if snapshot.data_as_of else "unknown"
        fields.append(Field("Data as of", as_of))
        # Shown to the second, like every time in a report; the record keeps
        # microseconds. Completion is shown when it says something more.
        if _moment(snapshot.taken_at) != as_of:
            fields.append(Field("Read completed", _moment(snapshot.taken_at)))
        if snapshot.modified_at is not None:
            fields.append(Field("Modified at", _moment(snapshot.modified_at)))
        fingerprint = "unavailable"
        reason = None
        if (
            snapshot.fingerprint_kind is not None
            and snapshot.fingerprint_covers is not None
        ):
            fingerprint = (
                f"{snapshot.fingerprint_kind.value.replace('_', ' ')} "
                f"{snapshot.fingerprint} "
                f"({snapshot.fingerprint_covers.value.replace('_', ' ')})"
            )
        elif snapshot.consistency is Consistency.CHECKPOINT:
            reason = snapshot.details.get("fingerprint_unavailable_reason")
            if reason:
                fingerprint = f"unavailable ({reason})"
        fields.append(Field("Fingerprint", fingerprint))
        fields.append(
            Field("Consistency", snapshot.consistency.value.replace("_", " "))
        )
        if snapshot.engine_version is not None:
            fields.append(Field("Engine version", snapshot.engine_version))
        fields.extend(
            Field(f"Source {key}", value)
            for key, value in snapshot.details.items()
            if not (reason and key == "fingerprint_unavailable_reason")
        )
    # What "missing" means in the checks, in the suite's terms, once.
    fields += [
        Field(f"Missing {name}" if name else "Missing", words)
        for name, words in result.missing.words()
    ]
    fields.extend(_problems(result, data=True))
    return Section("Data", tuple(fields))


def _run(result: RunResult) -> Section:
    fields = [
        Field("Run ID", result.run_id),
        # The caller's own links, one per line; the engine's job IDs are long
        # and many, and stay in the record.
        *(Field(f"Label {name}", value) for name, value in result.labels.items()),
        Field("Started at", _moment(result.started_at)),
        Field("Duration", duration(result.duration, places=2)),
        Field("Runtime", result.runtime),
    ]
    fields.extend(_problems(result, data=False))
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
    errors = {None if c.error is None else c.error.message for c in result.checks}
    shared = errors.pop() if len(errors) == 1 else None
    return Detail(shared, "error") if shared is not None else None


def _not_run_cause(result: RunResult) -> str:
    if result.delivery is not None and (problem := result.delivery.problem):
        return f"{problem} (see Delivery)"
    if result.error is not None and result.error.step is Step.READ:
        return "the data could not be read (see Data)"
    return "the checks could not be computed (see Run)"


def _problems(result: RunResult, *, data: bool) -> list[Field]:
    # Each problem is shown once, in the section of the step it happened in:
    # reading under Data, the rest under Run.
    problems: list[tuple[str, ErrorInfo]] = [("Warning", w) for w in result.warnings]
    if result.error is not None:
        problems.insert(0, ("Error", result.error))
    fields = []
    for label, problem in problems:
        if (problem.step is Step.READ) is not data:
            continue
        fields += [
            Field(label, problem.message),
            Field(f"{label} type", problem.type.value.replace("_", " ")),
            Field("Raised by", problem.raised_by),
        ]
        if problem.cause is not None:
            fields.append(Field("Cause", problem.cause))
    return fields


def _valid(result: RunResult) -> dict[str, str]:
    # What a valid value of each column with invalid values is, as the
    # warnings that count them say.
    return {
        str(warning.details["column"]): str(warning.details["expected"])
        for warning in result.warnings
        if "column" in warning.details and "expected" in warning.details
    }


def _row(
    check: CheckResult, *, row_errors: bool, read: int | None, valid: dict[str, str]
) -> Row:
    observed, required = shown_measure(check.observed, check.unit, check.required)
    details = (
        _detail(check, row_errors=row_errors),
        _skipped_note(check),
        _invalid_note(check, valid),
        _applies_note(check, read),
        _rounding_note(check),
    )
    return Row(
        status=check.status,
        check_id=check.check_id,
        description=check.description,
        details=tuple(detail for detail in details if detail is not None),
        observed=observed,
        required=required,
        failing=shown(check.failing),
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


def _invalid_note(check: CheckResult, valid: dict[str, str]) -> Detail | None:
    # Rows a check could not judge as declared did not pass; said for every
    # status, as skipped rows are.
    if not check.invalid:
        return None
    rows = _counted(check.invalid, "row")
    if not check.invalid_columns:
        # The record keeps no cause; these are the ones arithmetic can have.
        return Detail(
            f"{rows} invalid: arithmetic fails on them (a result does not fit "
            "signed Int64, a divisor is zero, or an integer is too large to "
            "convert to a float exactly)",
            "note",
        )
    reasons = [
        f"{name} is not {valid[name]}" if name in valid else f"{name} is invalid"
        for name in check.invalid_columns
    ]
    return Detail(f"{rows} invalid: {_either(tuple(reasons))}", "note")


def _applies_note(check: CheckResult, read: int | None) -> Detail | None:
    # A check with where= judged a subset; say which share of the data.
    if check.applies_to is None or read is None or check.applies_to == read:
        return None
    rows = "row" if read == 1 else "rows"
    return Detail(f"applies to {check.applies_to} of {read} {rows}", "note")


def _either(columns: tuple[str, ...]) -> str:
    if len(columns) <= 1:
        return "".join(columns)
    return f"{', '.join(columns[:-1])} or {columns[-1]}"


def _detail(check: CheckResult, *, row_errors: bool) -> Detail | None:
    match check.status:
        case Status.NOT_RUN:
            return None
        case Status.ERROR:
            if row_errors and check.error is not None:
                return Detail(check.error.message, "error")
            return None
        case Status.WARNED | Status.FAILED:
            if check.message is not None:
                return Detail(check.message, "message")
            return None
        case Status.PASSED:
            # "0 of 10000 rows are missing x" adds nothing to a pass. Tolerated
            # failures, and a pass with nothing observed, are worth a line.
            tolerated = check.failing is not None and check.failing > 0
            if check.message is not None and (tolerated or check.observed is None):
                return Detail(check.message, "note")
            return None
        case _:
            assert_never(check.status)
