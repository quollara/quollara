"""Suites and runs: where datasets, checks, and runtimes come together."""

# This is the only module that wires sources, rules, runtimes, and exports
# together; every other package depends on quollara.core alone.

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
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
from quollara.core.planning import CheckKeys, by_check_id, plan_checks
from quollara.core.result import (
    CheckResult,
    FailingRowsResult,
    RunResult,
    Severity,
    SnapshotInfo,
    Status,
)
from quollara.core.rule import Outcome, Rule, validate_ir
from quollara.core.runtime import ComputeResult, Runtime
from quollara.core.words import definition, in_words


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

    To check only some rows, such as today's, give the suite a ``where=``
    condition. The run then reads only those rows, where the runtime can::

        qa.Suite(
            "events",
            dataset=events,
            where=ir.col("day").eq(run_date),
            checks=[qa.rules.Unique("event_id")],
        )

    Attributes:
        name: Suite name, used in results and reports.
        dataset: The dataset to check.
        checks: The checks to run, in order, stored as a tuple.
        where: The condition that selects the rows to check, or None for
            every row. Every check runs as if the dataset held only the rows
            where it is true; rows where it is false or missing are left
            out. A check's own ``where=`` applies within those rows. It
            decides each row from that row alone, so it cannot use
            ``is_duplicated``, and it cannot use ``add``, which can fail.
    """

    name: str
    _: KW_ONLY
    dataset: Dataset
    checks: Sequence[Rule]
    where: ir.Expr | None = None

    def __post_init__(self) -> None:
        """Validates the suite and stores its checks as a tuple.

        Raises:
            ValueError: If ``name`` is empty.
            TypeError: If an item in ``checks`` is not a ``Rule``.
            SuiteDefinitionError: If a check cannot build its metrics or its
                description, its metrics or failing-row condition are not
                IR, its ``description=`` is not non-empty text, or two
                checks have the same ID; or if ``where`` is not an IR
                condition, or uses ``is_duplicated`` or ``add``.
        """
        if not self.name:
            raise ValueError("suite name must be a non-empty string")
        if self.where is not None:
            _check_where(self.where)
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
    """Runs every check in a suite on one read of its dataset.

    The runtime reads the dataset once, as a snapshot by default, computes every
    check on that read, and each check's rule decides from the computed values.
    If the suite has a ``where=`` condition, the read holds only the rows it
    selects. The result records what was read and when. Nothing is raised: if
    the data cannot be read, or the runtime fails, no check runs, every check
    is ``NOT_RUN``, and the run records the reason. A ``where=`` condition that
    does not fit the data, such as one naming a missing column, is a read
    error.

    Example::

        failures = qa.export.Memory()
        result = qa.run(suite, failing_rows=failures)
        failures.all()

    Args:
        suite: The suite to run.
        runtime: The runtime that computes the checks; a new
            :class:`~quollara.runtimes.polars.PolarsRuntime` by default.
        failing_rows: Where to keep the rows that fail each check, from the same
            read. Every check with a row-level condition keeps its rows,
            whatever its status. If they cannot be written, the run is
            ``ERROR`` and records why in ``failing_rows``; the checks keep
            their results. If nothing was read, nothing is written.

    Returns:
        The result of every check, in suite order. Its finish time includes
        writing the failing rows.
    """
    if runtime is None:
        # Imported here, so that importing Quollara does not load Polars.
        from quollara.runtimes.polars import PolarsRuntime

        runtime = PolarsRuntime()
    run_id = str(uuid.uuid4())
    started_at = _utc_now()
    plan = plan_checks(
        suite.checks,
        failing_rows=failing_rows is not None,
        limit=failing_rows.limit if failing_rows is not None else None,
    )

    def result_of(
        checks: tuple[CheckResult, ...],
        snapshot: SnapshotInfo | None,
        row_count: int | None = None,
        *,
        read_error: str | None = None,
        runtime_error: str | None = None,
        failing_rows: FailingRowsResult | None = None,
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
            read_error=read_error,
            runtime_error=runtime_error,
            failing_rows=failing_rows,
            where=None if suite.where is None else in_words(suite.where),
        )

    snapshot: SnapshotInfo | None = None
    read_error = runtime_error = None
    completed: RunResult | None = None
    try:
        # bind() reads nothing; entering its context reads the data.
        with runtime.bind(suite.dataset, where=suite.where) as execution:
            snapshot = execution.snapshot
            # Type errors are found once, here, so they read the same on
            # every runtime; the runtime is handed only well-typed keys.
            unreadable = execution.snapshot.unreadable_columns
            checked = typecheck.check_plan(plan, execution.schema, unreadable)
            computed = checked.completed(execution.compute(checked.plan))
            checks = tuple(
                _check_result(index, check, computed)
                for index, check in enumerate(suite.checks)
            )
            result = result_of(checks, snapshot, computed.row_count)

            # Failing rows are valid until the context ends, so they are
            # exported inside it.
            def captured() -> FailingRows:
                rows = (
                    computed.pending_rows.materialize()
                    if computed.pending_rows is not None
                    else computed.failing_rows
                )
                return by_check_id(suite.checks, rows)

            completed = _saved(result, failing_rows, captured)
            return completed
    except (UnsupportedDatasetError, SourceError) as exc:
        read_error = str(exc)
    except ExecutionError as exc:
        runtime_error = str(exc)
        if completed is not None:
            # A release failure cannot undo already computed checks or a
            # successful export. Keep them and expose the runtime failure.
            return replace(
                completed, runtime_error=runtime_error, finished_at=_utc_now()
            )
    # No check ran, so there are no failing rows to save, and any rows saved
    # before stay as they are.
    checks = tuple(_not_run(check) for check in suite.checks)
    unsaved = None
    if failing_rows is not None:
        unsaved = FailingRowsResult(failing_rows.location)
    return result_of(
        checks,
        snapshot,
        read_error=read_error,
        runtime_error=runtime_error,
        failing_rows=unsaved,
    )


def _saved(
    result: RunResult,
    destination: FailingRowDestination | None,
    captured: Callable[[], FailingRows],
) -> RunResult:
    """Saves the failing rows, if asked, and records when the run finished."""
    if destination is None:
        return result
    # The user asked for these rows, so a failed write must show in the
    # result rather than escape run() or pass silently. The checks' results
    # stand: only saving their rows failed.
    try:
        failing = captured()
        left_out = destination.receive(result, failing)
    except Exception as exc:
        reason = f"could not write failing rows to {destination.location}: {exc}"
        return _not_saved(result, destination, reason)
    if not _names_to_reasons(left_out):
        # The destination broke its contract, so what it kept is unknown.
        reason = (
            f"{type(destination).__name__} returned {type(left_out).__name__} for "
            "the columns it left out; it must return a mapping of column names "
            "to why, empty if it kept every column"
        )
        return _not_saved(result, destination, reason)
    rows = failing.rows.num_rows
    outcome = FailingRowsResult(destination.location, rows, left_out=left_out)
    return replace(result, failing_rows=outcome, finished_at=_utc_now())


def _not_saved(
    result: RunResult, destination: FailingRowDestination, reason: str
) -> RunResult:
    """Records that the failing rows were not saved, and why."""
    checks = tuple(replace(check, exported_rows=None) for check in result.checks)
    outcome = FailingRowsResult(destination.location, error=reason)
    return replace(result, checks=checks, failing_rows=outcome, finished_at=_utc_now())


def _names_to_reasons(value: object) -> bool:
    return isinstance(value, Mapping) and all(
        isinstance(name, str) and isinstance(reason, str)
        for name, reason in value.items()
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _check_where(where: ir.Expr) -> None:
    # The condition chooses the rows to read before any check runs, so it
    # must decide each row from that row alone, and never fail on one.
    try:
        ir.validate(where, ir.Expr)
    except TypeError as exc:
        raise SuiteDefinitionError(f"where=: {exc}") from exc
    for node in ir.walk(where):
        if isinstance(node, ir.IsDuplicated):
            raise SuiteDefinitionError(
                "where=: is_duplicated cannot choose the rows to check, since "
                "it compares each row with the others; use it in a check"
            )
        if isinstance(node, ir.Add):
            raise SuiteDefinitionError(
                "where=: add cannot choose the rows to check, since a sum can "
                "overflow, and a row whose sum fails can be neither kept nor "
                "left out; use it in a check"
            )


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
    keys = CheckKeys(index)
    metric_keys = {name: keys.metric(name) for name in check.metrics()}
    computed_keys = [*metric_keys.values()]
    if check.where is not None:
        computed_keys.append(keys.applies_to)
    errors = [computed.errors[key] for key in computed_keys if key in computed.errors]
    rows_error = computed.errors.get(keys.failing_rows)
    if rows_error is not None and rows_error not in errors:
        errors.append(f"could not find the failing rows: {rows_error}")
    exported = None
    if computed.failing_rows is not None:
        exported = computed.failing_rows.indices.get(keys.failing_rows)
    exported_rows = len(exported) if exported is not None else None
    if computed.pending_rows is not None:
        exported_rows = computed.pending_rows.counts.get(keys.failing_rows)
    if errors:
        return _errored(check, "; ".join(dict.fromkeys(errors)), exported_rows)

    values = {name: computed.values[key] for name, key in metric_keys.items()}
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
        applies_to = computed.values[keys.applies_to]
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


def _not_run(check: Rule) -> CheckResult:
    stated = definition(check)
    return CheckResult(
        check_id=check.check_id,
        rule_type=check.rule_type,
        description=check.description or stated,
        columns=check.referenced_columns,
        severity=check.severity,
        status=Status.NOT_RUN,
        definition=stated,
    )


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
