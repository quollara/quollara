"""Public entry points and the composition root.

This is the only module that wires sources, rules, runtimes, and reporting
together. Every other package depends on ``quollara.core`` alone.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import KW_ONLY, dataclass, replace
from datetime import UTC, datetime
from typing import assert_never

from quollara._version import __version__
from quollara.core import ir, typecheck
from quollara.core.dataset import Dataset
from quollara.core.errors import (
    ExecutionError,
    SourceError,
    SuiteDefinitionError,
    UnsupportedDatasetError,
)
from quollara.core.export import FailingRowDestination, FailingRows
from quollara.core.result import CheckResult, RunResult, Severity, SnapshotInfo, Status
from quollara.core.rule import Outcome, Rule, validate_ir
from quollara.core.runtime import ComputeResult, Plan, Runtime
from quollara.core.words import definition
from quollara.runtimes.polars import PolarsRuntime


@dataclass(frozen=True, eq=False)
class Suite:
    """A named set of checks to run against one dataset.

    The checks are validated when the suite is created, so definition
    mistakes fail before any data is read.

    Example::

        suite = qa.Suite(
            "orders",
            dataset=qa.sources.InMemory(df, name="orders"),
            checks=[qa.rules.NotNull("order_id")],
        )

    Attributes:
        name: Suite name, used in results and reports.
        dataset: The dataset to check.
        checks: The checks to run, in order, stored as a tuple.
    """

    name: str
    _: KW_ONLY
    dataset: Dataset
    checks: Sequence[Rule]

    def __post_init__(self) -> None:
        """Validates the suite and stores its checks as a tuple.

        Raises:
            ValueError: If ``name`` is empty.
            TypeError: If an item in ``checks`` is not a ``Rule``.
            SuiteDefinitionError: If a check cannot build its metrics or its
                description, its metrics or failing-row condition are not
                IR, its ``description=`` is not non-empty text, or two
                checks have the same ID.
        """
        if not self.name:
            raise ValueError("suite name must be a non-empty string")
        checks = tuple(self.checks)
        object.__setattr__(self, "checks", checks)

        first_index: dict[str, int] = {}
        for index, check in enumerate(checks):
            if not isinstance(check, Rule):
                raise TypeError(
                    f"checks[{index}] is not a Rule: got {type(check).__name__}"
                )
            _check_ir(check, index)
            check_id = _defined_id(check, index)
            _check_description(check, index, check_id)
            if check_id in first_index:
                raise SuiteDefinitionError(
                    f"duplicate check ID {check_id!r} "
                    f"(checks[{first_index[check_id]}] and checks[{index}]); "
                    "give one of them a name="
                )
            first_index[check_id] = index


def run(
    suite: Suite,
    *,
    runtime: Runtime | None = None,
    failing_rows: FailingRowDestination | None = None,
) -> RunResult:
    """Runs every check in a suite against one read of its dataset.

    The runtime chooses how to read the dataset. The default Polars runtime
    takes one snapshot of it: all of its data, read now and verified. The
    runtime computes the metrics of all checks on that read in a single pass,
    and each check's rule then decides from the computed values whether the
    data satisfied it. The result records the snapshot, so it says exactly
    what was checked and when.

    Example::

        failures = qa.export.Memory()
        result = qa.run(suite, failing_rows=failures)
        failures.all()

    Args:
        suite: The suite to run.
        runtime: The runtime that computes metrics. Defaults to a new
            :class:`~quollara.runtimes.polars.PolarsRuntime`.
        failing_rows: Where to export the rows that fail each check's
            row-level condition, captured from the same snapshot. Every check
            with a condition exports, whatever its status. Results only
            record how many rows were exported, and where. If the rows
            cannot be written, every check that exported is ``ERROR`` with
            the reason, keeping what it computed. The run also records an
            ``export_error``, even when no checks export rows.

    Returns:
        The result of every check, in suite order. If the runtime cannot read
        this kind of dataset, the data cannot be read, or the runtime fails as
        a whole, every check has status ``ERROR`` with the reason; nothing is
        raised. The run records an ``execution_error``, including for a suite
        without checks. A check
        whose failing rows could not be exported is also ``ERROR``. The run's
        finish time includes the requested export, whether it succeeds or fails.
    """
    runtime = runtime if runtime is not None else PolarsRuntime()
    run_id = str(uuid.uuid4())
    started_at = _utc_now()
    plan = _plan(suite, failing_rows)

    def result_of(
        checks: tuple[CheckResult, ...],
        snapshot: SnapshotInfo | None,
        row_count: int | None = None,
        execution_error: str | None = None,
    ) -> RunResult:
        return RunResult(
            run_id=run_id,
            suite=suite.name,
            dataset=suite.dataset.name,
            runtime=runtime.name,
            quollara_version=__version__,
            started_at=started_at,
            finished_at=_utc_now(),
            row_count=row_count,
            checks=checks,
            snapshot=snapshot,
            execution_error=execution_error,
        )

    snapshot: SnapshotInfo | None = None
    try:
        # bind() reads nothing; entering its context reads the data.
        with runtime.bind(suite.dataset) as execution:
            snapshot = execution.snapshot
            # Type errors are found once, here, so they read the same on
            # every runtime; the runtime is handed only well-typed keys.
            checked = typecheck.check_plan(plan, execution.schema)
            computed = checked.completed(execution.compute(checked.plan))
            checks = tuple(
                _check_result(index, check, computed)
                for index, check in enumerate(suite.checks)
            )
            result = result_of(checks, snapshot, computed.row_count)
            # Failing rows are valid until the context ends, so they are
            # exported inside it.
            return _finished(result, failing_rows, _by_check_id(suite, computed))
    except (UnsupportedDatasetError, SourceError, ExecutionError) as exc:
        execution_error = str(exc)
        checks = tuple(_errored(check, execution_error) for check in suite.checks)
        result = result_of(checks, snapshot, execution_error=execution_error)
        return _finished(result, failing_rows, FailingRows.none())


def _finished(
    result: RunResult,
    destination: FailingRowDestination | None,
    failing: FailingRows,
) -> RunResult:
    """Exports the failing rows, if asked, and records when the run finished."""
    if destination is None:
        return result
    result = _export(destination, result, failing)
    return replace(result, finished_at=_utc_now())


def _plan(suite: Suite, failing_rows: FailingRowDestination | None) -> Plan:
    """Merges every check's metrics, and conditions if asked, into one plan.

    A check with ``where=`` has its metrics and condition scoped to the rows
    the condition selects, and one more metric that counts those rows.
    """
    metrics: dict[str, ir.Agg] = {}
    conditions: dict[str, ir.Expr] = {}
    scopes: dict[str, ir.Expr] = {}
    for index, check in enumerate(suite.checks):
        keys = []
        for name, metric in check.metrics().items():
            metrics[_key(index, name)] = metric
            keys.append(_key(index, name))
        condition = check.failing_rows() if failing_rows is not None else None
        if condition is not None:
            conditions[_export_key(index)] = condition
            keys.append(_export_key(index))
        if check.where is not None:
            metrics[_applies_key(index)] = ir.row_count()
            keys.append(_applies_key(index))
            scopes.update(dict.fromkeys(keys, check.where))
    return Plan(
        metrics=metrics,
        failing_rows=conditions,
        failing_rows_limit=failing_rows.limit if failing_rows is not None else None,
        scopes=scopes,
    )


def _export(
    destination: FailingRowDestination, result: RunResult, failing: FailingRows
) -> RunResult:
    # The user asked for these rows, so a failed write must show in the
    # result rather than escape run() or pass silently.
    try:
        destination.receive(result, failing)
    except Exception as exc:
        reason = f"could not write failing rows to {destination.location}: {exc}"
        checks = tuple(_unexported(check, reason) for check in result.checks)
        return replace(result, checks=checks, export_error=reason)
    return replace(result, exported_to=destination.location)


def _unexported(check: CheckResult, reason: str) -> CheckResult:
    if check.exported_rows is None:
        return check
    error = reason if check.error is None else f"{check.error}; {reason}"
    return replace(check, status=Status.ERROR, error=error, exported_rows=None)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _key(index: int, metric_name: str) -> str:
    # The check's position is unique and contains no ".", so keys from
    # different checks cannot collide, whatever their metric names are.
    return f"{index}.{metric_name}"


def _applies_key(index: int) -> str:
    # No "." as in metric keys, and not only digits as in export keys.
    return f"{index}:applies_to"


def _export_key(index: int) -> str:
    # Metric keys always contain a ".", so a bare position cannot collide.
    return str(index)


def _by_check_id(suite: Suite, computed: ComputeResult) -> FailingRows:
    """Re-keys captured failing rows from plan keys to check IDs."""
    if computed.failing_rows is None:
        return FailingRows.none()
    captured = computed.failing_rows
    indices = {
        check.check_id: captured.indices[_export_key(index)]
        for index, check in enumerate(suite.checks)
        if _export_key(index) in captured.indices
    }
    return FailingRows(rows=captured.rows, indices=indices)


def _check_ir(check: Rule, index: int) -> None:
    # A rule must hand the runtime IR. Anything else, such as the bool that
    # Python's == gives, would otherwise fail only when the suite runs.
    try:
        metrics = check.metrics()
        condition = check.failing_rows()
    except Exception as exc:
        raise SuiteDefinitionError(
            f"checks[{index}] ({check.rule_type}) could not be defined: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    try:
        validate_ir(check, metrics, condition)
    except TypeError as exc:
        message = f"checks[{index}] ({check.rule_type}): {exc}"
        raise SuiteDefinitionError(message) from exc


def _defined_id(check: Rule, index: int) -> str:
    try:
        check.describe()
        return check.check_id
    except Exception as exc:
        raise SuiteDefinitionError(
            f"checks[{index}] ({check.rule_type}) could not be defined: "
            f"{type(exc).__name__}: {exc}"
        ) from exc


def _check_description(check: Rule, index: int, check_id: str) -> None:
    # An author's description is shown as written, so it must say something.
    text = check.description
    if text is None or (isinstance(text, str) and text.strip()):
        return
    raise SuiteDefinitionError(
        f"checks[{index}] ({check_id}): description must be non-empty text, "
        f"got {text!r}"
    )


def _check_result(index: int, check: Rule, computed: ComputeResult) -> CheckResult:
    keys = {name: _key(index, name) for name in check.metrics()}
    computed_keys = [*keys.values()]
    if check.where is not None:
        computed_keys.append(_applies_key(index))
    errors = [computed.errors[key] for key in computed_keys if key in computed.errors]
    export_error = computed.errors.get(_export_key(index))
    if export_error is not None and export_error not in errors:
        errors.append(f"could not export failing rows: {export_error}")
    exported = None
    if computed.failing_rows is not None:
        exported = computed.failing_rows.indices.get(_export_key(index))
    exported_rows = len(exported) if exported is not None else None
    if errors:
        return _errored(check, "; ".join(dict.fromkeys(errors)), exported_rows)

    values = {name: computed.values[key] for name, key in keys.items()}
    try:
        outcome = check.evaluate(values)
    except Exception as exc:
        message = f"evaluate raised {type(exc).__name__}: {exc}"
        return _errored(check, message, exported_rows)
    if not isinstance(outcome, Outcome):
        kind = type(outcome).__name__
        message = f"evaluate returned {kind}, not an Outcome"
        return _errored(check, message, exported_rows)

    stated = definition(check)
    applies_to = None
    if check.where is not None:
        applies_to = computed.values[_applies_key(index)]
    return CheckResult(
        check_id=check.check_id,
        rule_type=check.rule_type,
        description=check.description or stated,
        columns=check.referenced_columns,
        severity=check.severity,
        status=Status.PASSED if outcome.passed else _violation(check.severity),
        definition=stated,
        observed=outcome.observed,
        unit=outcome.unit,
        required=outcome.required,
        failing_count=outcome.failing_count,
        skipped=outcome.skipped,
        missing_columns=outcome.missing_columns,
        applies_to=applies_to,
        message=outcome.message,
        exported_rows=exported_rows,
    )


def _violation(severity: Severity) -> Status:
    match severity:
        case Severity.ERROR:
            return Status.FAILED
        case Severity.WARN:
            return Status.WARNED
        case _:
            assert_never(severity)


def _errored(check: Rule, error: str, exported_rows: int | None = None) -> CheckResult:
    stated = definition(check)
    return CheckResult(
        check_id=check.check_id,
        rule_type=check.rule_type,
        description=check.description or stated,
        columns=check.referenced_columns,
        severity=check.severity,
        status=Status.ERROR,
        definition=stated,
        error=error,
        exported_rows=exported_rows,
    )
