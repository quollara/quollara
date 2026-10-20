"""What a report shows, decided once for every format.

Renderers lay out a :class:`ReportView` and decide nothing about content, so
the console, text, and HTML reports always show the same facts.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, assert_never

from quollara.core.result import CheckResult, RunResult, SnapshotInfo, Status
from quollara.report._values import duration, shown, shown_pair

type DetailKind = Literal["error", "message", "note"]
"""Why a detail line is shown: an error, a problem found, or a passing note."""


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
    detail: Detail | None
    observed: str
    expected: str
    failing: str
    exported: str


@dataclass(frozen=True)
class SnapshotLine:
    """What was checked: its source, and the facts about when."""

    source: str
    facts: tuple[str, ...]


@dataclass(frozen=True)
class ReportView:
    """Everything a report shows, formatted, in order."""

    suite: str
    status: Status
    facts: tuple[str, ...]
    status_counts: Mapping[Status, int]
    snapshot: SnapshotLine | None
    exported_to: str | None
    run: tuple[str, ...]
    shared_error: str | None
    rows: tuple[Row, ...]
    shows_exported: bool


def view(result: RunResult) -> ReportView:
    """Returns what every report shows for a run."""
    shared_error = _shared_error(result)
    rows = (_row(check, row_errors=shared_error is None) for check in result.checks)
    return ReportView(
        suite=result.suite,
        status=result.status,
        facts=(
            f"dataset {result.dataset}",
            "row count unknown"
            if result.row_count is None
            else _counted(result.row_count, "row"),
            _checks_summary(result),
            duration(result.duration, places=2),
        ),
        status_counts=result.status_counts,
        snapshot=_snapshot_line(result.snapshot) if result.snapshot else None,
        exported_to=result.exported_to,
        run=(
            f"run {result.run_id}",
            result.runtime,
            result.started_at.isoformat(timespec="seconds"),
            f"quollara {result.quollara_version}",
        ),
        shared_error=shared_error,
        rows=tuple(rows),
        shows_exported=result.exported_to is not None,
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


def _snapshot_line(snapshot: SnapshotInfo) -> SnapshotLine:
    facts = []
    if snapshot.modified_at is not None:
        facts.append(f"modified {snapshot.modified_at.isoformat(timespec='seconds')}")
    facts.append(f"taken {snapshot.taken_at.isoformat(timespec='seconds')}")
    if snapshot.sha256 is not None:
        facts.append(f"sha256 {snapshot.sha256[:12]}")
    return SnapshotLine(snapshot.source, tuple(facts))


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


def _row(check: CheckResult, *, row_errors: bool) -> Row:
    observed, expected = shown_pair(check.observed, check.expected)
    return Row(
        status=check.status,
        check_id=check.check_id,
        description=check.description,
        detail=_detail(check, row_errors=row_errors),
        observed=observed,
        expected=expected,
        failing=shown(check.failing_count),
        exported=shown(check.exported_rows),
    )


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
            # "0 of 10000 rows are null" adds nothing to a pass. Tolerated
            # failures, and a pass with nothing observed, are worth a line.
            tolerated = check.failing_count is not None and check.failing_count > 0
            if check.message is not None and (tolerated or check.observed is None):
                return Detail(check.message, "note")
            return None
        case _:
            assert_never(check.status)
