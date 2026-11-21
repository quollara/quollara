"""Run results built by hand, so that report tests involve no runtime."""

from datetime import UTC, datetime, timedelta

from support.definitions import result_definition

from quollara.core.errors import ErrorType
from quollara.core.reasons import StoppedBy
from quollara.core.result import (
    CheckResult,
    DeliveryResult,
    ErrorInfo,
    Requirement,
    RunResult,
    Scalar,
    Severity,
    SourceInfo,
    Status,
    Step,
    Unit,
)

ALL = Requirement(minimum=1.0)
"""A share required to be 100%, as for a rule without ``mostly``."""

STARTED = datetime(2026, 10, 19, 14, 3, 7, 120004, tzinfo=UTC)
RUN_STEPS = [step for step in Step if step is not Step.DECIDE]
"""The steps a run can stop at; only a check stops at ``decide``."""
RUN_ID = "3f2a9c1e-5b7d-4e0a-9c41-2d8f6a1b0e77"


def check(
    check_id: str = "not_null:order_id",
    status: Status = Status.PASSED,
    *,
    description: str = "order_id has no missing values",
    observed: Scalar = 1.0,
    unit: Unit | None = Unit.SHARE,
    required: Requirement | None = ALL,
    failing: int | None = 0,
    skipped: int | None = None,
    missing_columns: tuple[str, ...] = (),
    invalid: int = 0,
    invalid_columns: tuple[str, ...] = (),
    applies_to: int = 10000,
    message: str | None = None,
) -> CheckResult:
    """A check that decided; it judged rows one by one unless both counts are None.

    It applies to every row a run read, by default, and its passing rows are
    the rest.
    """
    passing = None
    if failing is not None or skipped is not None:
        failing, skipped = failing or 0, skipped or 0
        passing = applies_to - failing - skipped - invalid
    return CheckResult(
        definition=result_definition(check_id.split(":")[0]),
        check_id=check_id,
        rule_type=check_id.split(":")[0],
        description=description,
        columns=(),
        severity=Severity.WARN if status is Status.WARNED else Severity.ERROR,
        status=status,
        observed=observed,
        unit=unit,
        required=required,
        applies_to=applies_to,
        passing=passing,
        failing=failing,
        skipped=skipped,
        invalid=invalid,
        missing_columns=missing_columns,
        invalid_columns=invalid_columns,
        message=message,
    )


def errored(
    check_id: str = "in_set:state",
    message: str = "Could not compute the check: column 'state' not found.",
    *,
    description: str = "state is one of 'new', 'paid', 'shipped'",
) -> CheckResult:
    """A check that could not compute, with ``message`` as its error's."""
    error = ErrorInfo(Step.COMPUTE, ErrorType.NOT_FOUND, "PolarsRuntime", message)
    return CheckResult(
        definition=result_definition(check_id.split(":")[0]),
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
    stopped_by: StoppedBy = "run",
) -> CheckResult:
    return CheckResult(
        definition=result_definition(check_id.split(":")[0]),
        check_id=check_id,
        rule_type=check_id.split(":")[0],
        description=description,
        columns=(),
        severity=Severity.ERROR,
        status=Status.NOT_RUN,
        stopped_by=stopped_by,
    )


def problem(
    step: Step,
    message: str = "Could not read dataset 'orders': no such file. No check ran.",
    *,
    error_type: ErrorType = ErrorType.NOT_FOUND,
    raised_by: str = "File",
    cause: str | None = "FileNotFoundError",
) -> ErrorInfo:
    """A run's error or warning, at ``step``."""
    return ErrorInfo(step, error_type, raised_by, message, cause=cause)


def run_result(
    *checks: CheckResult,
    row_count: int | None = 10000,
    duration: timedelta = timedelta(microseconds=421337),
    source: SourceInfo | None = None,
    error: ErrorInfo | None = None,
    warnings: tuple[ErrorInfo, ...] = (),
    delivery: DeliveryResult | None = None,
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
        source=source,
        error=error,
        warnings=warnings,
        delivery=delivery,
    )


RESULT = run_result(check())
