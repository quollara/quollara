"""Run results built by hand, so that report tests involve no runtime."""

from datetime import UTC, datetime, timedelta

from quollara.core.result import (
    CheckResult,
    FailingRowsResult,
    Requirement,
    RunResult,
    Scalar,
    Severity,
    SnapshotInfo,
    Status,
    Unit,
)

ALL = Requirement(minimum=1.0)
"""A share required to be 100%, as for a rule without ``mostly``."""

STARTED = datetime(2026, 10, 19, 14, 3, 7, 120004, tzinfo=UTC)
RUN_ID = "3f2a9c1e-5b7d-4e0a-9c41-2d8f6a1b0e77"


def check(
    check_id: str = "not_null:order_id",
    status: Status = Status.PASSED,
    *,
    description: str = "order_id has no missing values",
    observed: Scalar = 1.0,
    unit: Unit | None = Unit.SHARE,
    required: Requirement | None = ALL,
    failing_count: int | None = 0,
    skipped: int | None = None,
    missing_columns: tuple[str, ...] = (),
    applies_to: int | None = None,
    message: str | None = None,
    exported_rows: int | None = None,
) -> CheckResult:
    return CheckResult(
        check_id=check_id,
        rule_type=check_id.split(":")[0],
        description=description,
        columns=(),
        severity=Severity.WARN if status is Status.WARNED else Severity.ERROR,
        status=status,
        observed=observed,
        unit=unit,
        required=required,
        failing_count=failing_count,
        skipped=skipped,
        missing_columns=missing_columns,
        applies_to=applies_to,
        message=message,
        exported_rows=exported_rows,
    )


def errored(
    check_id: str = "in_set:state",
    error: str = "column 'state' not found",
    *,
    description: str = "state is one of 'new', 'paid', 'shipped'",
) -> CheckResult:
    return CheckResult(
        check_id=check_id,
        rule_type=check_id.split(":")[0],
        description=description,
        columns=(),
        severity=Severity.ERROR,
        status=Status.ERROR,
        error=error,
    )


def not_run(
    check_id: str = "not_null:order_id",
    *,
    description: str = "order_id has no missing values",
) -> CheckResult:
    return CheckResult(
        check_id=check_id,
        rule_type=check_id.split(":")[0],
        description=description,
        columns=(),
        severity=Severity.ERROR,
        status=Status.NOT_RUN,
    )


def run_result(
    *checks: CheckResult,
    row_count: int | None = 10000,
    duration: timedelta = timedelta(microseconds=421337),
    snapshot: SnapshotInfo | None = None,
    failing_rows: FailingRowsResult | None = None,
    read_error: str | None = None,
    runtime_error: str | None = None,
) -> RunResult:
    return RunResult(
        run_id=RUN_ID,
        suite="orders",
        dataset="orders",
        runtime="polars",
        quollara_version="0.1.0",
        started_at=STARTED,
        finished_at=STARTED + duration,
        row_count=row_count,
        checks=checks,
        snapshot=snapshot,
        read_error=read_error,
        runtime_error=runtime_error,
        failing_rows=failing_rows,
    )


def saved(location: str, rows: int = 0) -> FailingRowsResult:
    """Failing rows that a run saved at ``location``."""
    return FailingRowsResult(location, rows=rows)


RESULT = run_result(check())
