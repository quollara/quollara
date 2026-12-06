"""Suites and runs: where datasets, checks, and runtimes come together."""

# This is the only module that wires sources, rules, and runtimes
# together; every other package depends on quollara.core alone.

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import KW_ONLY, dataclass, field, replace
from datetime import UTC, datetime
from types import FrameType
from typing import assert_never

import pyarrow as pa

from quollara._version import __version__
from quollara.core import engine_jobs, ir, typecheck
from quollara.core._declaration import record as record_definition
from quollara.core.capture import FailingRows as CapturedFailingRows
from quollara.core.dataset import Dataset
from quollara.core.definition import CheckDefinition
from quollara.core.delivery import (
    Deciding,
    Deliverable,
    Delivery,
    Finding,
    Partitioned,
    columns_of,
)
from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    QuollaraError,
    SourceError,
    SuiteDefinitionError,
    UnsupportedDatasetError,
    cause_of,
    causes,
    details_of,
    engine_code_of,
    error_type_of,
    helps_of,
    reason_of,
)
from quollara.core.missing import Kind, Missing
from quollara.core.planning import (
    CheckKeys,
    by_check_id,
    invalid_values_key,
    marked_plan,
    markers,
    plan_checks,
    row_expressions,
)
from quollara.core.result import (
    CheckResult,
    ErrorInfo,
    HasCheckId,
    RunResult,
    Severity,
    SourceInfo,
    SourceKind,
    Status,
    Step,
    checked_labels,
)
from quollara.core.rule import Outcome, Rule, columns_read, validate_ir
from quollara.core.runtime import (
    ComputeResult,
    Execution,
    InvalidValues,
    Plan,
    Runtime,
)
from quollara.core.words import in_words, statement


@dataclass(frozen=True, eq=False)
class Suite:
    """A named set of checks to run against one dataset.

    The checks are validated when the suite is created, so definition
    mistakes fail before any data is read.

    Example:
        ```python
        suite = qa.Suite(
            "orders",
            dataset=qa.sources.InMemory(df, name="orders"),
            checks=[qa.rules.NotNull("order_id")],
        )
        ```

    To check only some rows, such as today's, give the suite a ``where=``
    condition. The run then reads only those rows, where the runtime can:

    ```python
    qa.Suite(
        "events",
        dataset=events,
        where=ir.col("day").eq(run_date),
        checks=[qa.rules.Unique("event_id")],
    )
    ```

    To check a delivery, such as a day's files, before its rows, give the
    suite a ``delivery=``. The run first decides whether the delivery is
    there, can be read, has the expected columns and enough rows; if not, the
    run fails and no check runs:

    ```python
    qa.Suite(
        "holdings_daily",
        dataset=holdings,
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=run_date),
            expected_schema=HOLDINGS,
        ),
        checks=[qa.rules.NotNull("account_id")],
    )
    ```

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
        delivery: What the delivery the suite checks is expected to be, or
            None to check the rows alone. With a delivery, its adapter
            chooses the rows, so ``where=`` is refused.
        missing: What counts as missing besides no value, for every check:
            a list of kinds for every column, such as ``[qa.NAN]``, the
            default, or ``qa.Missing(...)`` with each column's own markers.
            ``[]`` makes a NaN a value. Stored as a ``qa.Missing``.
    """

    name: str
    _: KW_ONLY
    dataset: Dataset
    checks: Sequence[Rule]
    where: ir.Expr | None = None
    delivery: Delivery | None = None
    missing: Missing | Sequence[Kind] = field(default_factory=Missing)
    _declared_checks: tuple[CheckResult, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Validates the suite and stores its checks as a tuple.

        Raises:
            ValueError: If ``name`` or the dataset's name is empty.
            TypeError: If ``name`` or the dataset's name is not text, or an
                item in ``checks`` is not a ``Rule``.
            SuiteDefinitionError: If a check cannot build its metrics or its
                description, its metrics or failing-row condition are not
                IR, its ID or ``description=`` is not non-empty text, or two
                checks have the same ID; if ``where`` is not a valid condition;
                if a revision or declaration cannot be recorded; or if the
                delivery's adapter does not apply to the dataset, or comes
                with a ``where``.
            TypeError: If ``delivery`` is not a ``qa.Delivery``, or
                ``missing`` is neither a list of kinds nor a ``qa.Missing``.
        """
        _require_text(self.name, "suite name")
        _require_text(self.dataset.name, "dataset name")
        object.__setattr__(self, "missing", Missing.of(self.missing))
        if self.where is not None:
            _check_where(self.where)
        if self.delivery is not None:
            if not isinstance(self.delivery, Delivery):
                given = type(self.delivery).__name__
                raise TypeError(f"delivery must be a qa.Delivery, got {given}")
            if self.where is not None:
                raise SuiteDefinitionError(
                    "a suite with a delivery= takes its rows from the delivery's "
                    "availability, so it cannot also have where=; use "
                    "qa.delivery.TablePartition(...) to choose the rows"
                )
            self.delivery.availability.check(self.dataset)
        checks = tuple(self.checks)
        object.__setattr__(self, "checks", checks)

        first_index: dict[str, int] = {}
        declared_checks = []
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
            definition = _definition(check, index, check_id, self._missing)
            declared_checks.append(_not_run(check, definition))
        object.__setattr__(self, "_declared_checks", tuple(declared_checks))

    @property
    def _missing(self) -> Missing:
        """What counts as missing, as the ``qa.Missing`` it is once created."""
        assert isinstance(self.missing, Missing)
        return self.missing

    def _validate_unchanged(self) -> None:
        """Refuses to run checks whose declaration changed after the suite.

        A rule is frozen, but a list it holds can still be changed. The
        recorded definitions would then not be those that run.

        Raises:
            SuiteDefinitionError: Naming the first check that changed.
        """
        for check, declared in zip(self.checks, self._declared_checks, strict=True):
            try:
                unchanged = (
                    check.check_id == declared.check_id
                    and record_definition(check, self._missing) == declared.definition
                )
            except Exception:
                unchanged = False
            if not unchanged:
                raise SuiteDefinitionError(
                    f"check {declared.check_id!r} changed after the suite was created",
                    error_type=ErrorType.INVALID_DEFINITION,
                    helps="Create the suite again after changing a check.",
                )


class FailingRows:
    """An in-memory view of the last run whose failing rows were loaded.

    Example:
        ```python
        failures = qa.FailingRows(limit=100)
        result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
        failures.all()                                   # every failing row once
        failures.for_check("not_null:customer_email")    # one check's rows
        ```

    Pass this view to ``qa.run(..., failing_rows=...)`` to request capture.
    Every check with a row-level condition captures its failing rows,
    whatever its status, so a passing check captures the rows it tolerated.
    A failed read or transfer leaves earlier rows and their ``run_id`` alone.
    Rows stay outside the run result, including when it is serialized.
    """

    def __init__(self, *, limit: int | None = None) -> None:
        """Creates an empty view.

        Args:
            limit: The most failing rows to keep per check, in read order.
                None keeps every failing row.

        Raises:
            ValueError: If limit is negative.
        """
        if limit is not None and limit < 0:
            raise ValueError("limit must not be negative")
        self._limit = limit
        self._run_id: str | None = None
        self._rows: CapturedFailingRows | None = None

    @property
    def limit(self) -> int | None:
        """The most rows to keep per check; None keeps all."""
        return self._limit

    @property
    def run_id(self) -> str | None:
        """The run whose rows are held, or None before a successful load."""
        return self._run_id

    @property
    def check_ids(self) -> tuple[str, ...]:
        """The checks whose rows were captured, in suite order.

        A check whose rows all passed is included, with no rows.
        """
        return () if self._rows is None else self._rows.check_ids

    @property
    def left_out(self) -> Mapping[str, str]:
        """The dataset's columns the rows leave out, each with why.

        A column Quollara cannot read exactly, such as a PostgreSQL array,
        cannot be sent, so its rows come without it. Empty when every
        column is there, and before a run loads rows.
        """
        return {} if self._rows is None else dict(self._rows.left_out)

    def all(self) -> pa.Table:
        """Returns every captured row once, with the checks it failed.

        Returns:
            The original columns and types plus a ``failed_checks`` column
            of check IDs in suite order. Leading underscores are added to
            its name until it differs from the original columns.

        Raises:
            LookupError: If no run has successfully loaded rows into this view.
        """
        return self._held().combined()

    def for_check(self, check: str | HasCheckId) -> pa.Table:
        """Returns one check's captured rows with the original schema.

        Args:
            check: A check ID, such as ``"not_null:order_id"`` or the
                ``name=`` given to the check, or the rule object itself.

        Returns:
            The check's rows in read order; an empty table if none failed.

        Raises:
            LookupError: If no run has successfully loaded rows into this view.
            KeyError: If the check was not in the run, has no row-level
                condition, or its condition could not be computed.
        """
        return self._held().for_check(check)

    def invalid(self, check: str | HasCheckId) -> pa.Table:
        """Returns the rows that were invalid for one check, as they were read.

        A row is invalid for a check where one of its expressions fails on
        it, such as an ``add`` that overflows. Such rows are found for every
        check whose expressions can fail, and kept within the same
        ``limit``.

        Args:
            check: A check ID, or the rule object itself.

        Returns:
            The check's invalid rows in read order, with the original
            schema; an empty table if it had none.

        Raises:
            LookupError: If no run has successfully loaded rows into this view.
            KeyError: If the run looked for neither the check's failing rows
                nor its invalid rows.
        """
        return self._held().invalid_for(check)

    def _held(self) -> CapturedFailingRows:
        if self._rows is None:
            raise LookupError(
                "no failing rows yet: pass this view to "
                "qa.run(..., failing_rows=...) first"
            )
        return self._rows

    def _keep(self, run_id: str, rows: CapturedFailingRows) -> None:
        self._rows = rows
        self._run_id = run_id


def run(
    suite: Suite,
    *,
    runtime: Runtime,
    failing_rows: FailingRows | None = None,
    labels: Mapping[str, str] | None = None,
) -> RunResult:
    """Runs every check in a suite on one read of its dataset.

    The runtime reads the dataset once, as a snapshot by default, computes every
    check on that read, and each check's rule decides from the computed values.
    If the suite has a ``where=`` condition, the read holds only the rows it
    selects. The result records what was read and when.

    Once it starts, nothing is raised: whatever fails, and wherever, the
    result's ``error`` says where the run stopped, what went wrong, and why.
    If the data cannot be read, or the checks cannot be computed, every
    check is ``NOT_RUN``. A check that cannot decide is ``ERROR``, and its
    own ``error`` says why in the same way; the other checks are not
    affected.
    A ``where=`` condition that does not fit the data, such as one naming a
    missing column, stops the run while reading. Once the checks are decided
    they keep their results, even if loading the failing rows or cleaning
    up fails. A failure after the run's error is one of its ``warnings``,
    as is each column with invalid values; affected rows are ``invalid``.
    Each error and failure is also logged in full by the ``quollara`` logger,
    as is a check's error that came from another library or the rule's own
    code. Invalid values are counted in warnings without their contents.
    Every check keeps its definition and version, even when the run cannot
    read the data. A check whose declaration changed after its suite was
    created, such as a list it holds, stops the run before anything is read.
    The result records the engine's ID for each piece of work it sent, where
    the engine gives one.

    Example:
        ```python
        failures = qa.FailingRows()
        result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
        failures.all()
        ```

    Args:
        suite: The suite to run.
        runtime: The runtime that reads the data and computes the checks,
            such as ``PolarsRuntime`` for
            files, or the runtime of the engine that holds the table.
        failing_rows: An in-memory view to load from the same read. Every
            check with a row-level condition captures its rows, whatever its
            status. If loading them fails, the run is ``ERROR`` and records
            why; the checks keep their results and the view keeps its
            earlier rows and run ID.
        labels: Text to record with the run, by name, to tie it to what
            started it, such as ``{"pipeline": "daily_orders"}``. Quollara
            gives no name a meaning. Labels go wherever the record goes, so
            they should hold no secrets or personal data.

    Returns:
        The result of every check, in suite order. Its finish time includes
        loading the failing rows.

    Raises:
        TypeError: If ``suite`` is not a ``Suite``, ``runtime`` is not a
            runtime (a runtime class is not one: make one from it),
            ``failing_rows`` is not a ``FailingRows``, ``labels`` is not
            a mapping, or a label's name or value is not text. Nothing has
            run.
        ValueError: If a label's name is empty. Nothing has run.
    """
    _check_arguments(suite, runtime, failing_rows)
    given = dict(checked_labels({} if labels is None else labels))
    run_id = str(uuid.uuid4())
    with engine_jobs.recording(run_id) as log:
        result = _run(suite, runtime, failing_rows, run_id, given, log)
    return replace(result, engine_jobs=log.jobs)


def _check_arguments(suite: object, runtime: object, failing_rows: object) -> None:
    """Refuses arguments that cannot make a run, before anything runs.

    Args:
        suite: What the caller gave as the suite.
        runtime: What the caller gave as the runtime.
        failing_rows: What the caller gave as the failing rows' view.

    Raises:
        TypeError: If an argument is not of the kind ``run`` takes. The
            message names the argument, what it takes and the type given.
    """
    if not isinstance(suite, Suite):
        raise TypeError(f"suite must be a qa.Suite, got {type(suite).__name__}")
    if isinstance(runtime, type):
        raise TypeError(
            f"runtime must be a runtime, such as {runtime.__name__}(), "
            f"got the class {runtime.__name__}"
        )
    if not isinstance(runtime, Runtime):
        raise TypeError(
            "runtime must be a runtime, such as PolarsRuntime(), "
            f"got {type(runtime).__name__}"
        )
    if failing_rows is not None and not isinstance(failing_rows, FailingRows):
        raise TypeError(
            f"failing_rows must be a qa.FailingRows, got {type(failing_rows).__name__}"
        )


def _run(
    suite: Suite,
    runtime: Runtime,
    failing_rows: FailingRows | None,
    run_id: str,
    labels: Mapping[str, str],
    log: engine_jobs.Log,
) -> RunResult:
    """Runs a suite, telling the log which step the run is in."""
    started_at = _utc_now()
    delivery = suite.delivery
    # With a delivery, its adapter chooses the rows; without, where= does.
    selection = suite.where if delivery is None else delivery.availability.selection()
    # Every column reference sees the suite's markers as missing, so the rows
    # read, every check and every condition agree about a row.
    missing = suite._missing
    reading = (
        None
        if selection is None
        else ir.marked(selection, lambda name: markers(missing, name))
    )
    deciding: Deciding | None = None

    def result_of(
        checks: tuple[CheckResult, ...],
        snapshot: SourceInfo | None,
        row_count: int | None = None,
        *,
        error: ErrorInfo | None = None,
    ) -> RunResult:
        return RunResult(
            warnings=read_warnings,
            run_id=run_id,
            suite=suite.name,
            dataset=suite.dataset.name,
            runtime=runtime.name,
            quollara_version=__version__,
            started_at=started_at,
            finished_at=_utc_now(),
            row_count=row_count,
            checks=checks,
            source=snapshot,
            error=error,
            where=None if selection is None else in_words(selection),
            slice=ir.slice_of(selection),
            labels=labels,
            delivery=None if deciding is None else deciding.result(snapshot),
            missing=missing,
        )

    def undelivered(snapshot: SourceInfo | None, rows: int | None) -> RunResult:
        # No check runs on a delivery that is not as expected; each says why.
        assert deciding is not None
        decided = deciding.result(snapshot)
        checks = tuple(
            replace(check, message=decided.problem, stopped_by=decided.failed_step)
            for check in suite._declared_checks
        )
        return result_of(checks, snapshot, rows)

    def stopped(step: Step, exc: Exception) -> ErrorInfo:
        return _error_info(step, exc, suite.dataset, runtime)

    snapshot: SourceInfo | None = None
    # Columns with invalid values, which every result keeps, whatever follows.
    read_warnings: tuple[ErrorInfo, ...] = ()
    # Where the run is, so a failure says where it stopped, whatever its class.
    step = Step.COMPUTE
    completed: RunResult | None = None
    try:
        suite._validate_unchanged()
        step = Step.READ
        dataset = suite.dataset
        if delivery is not None:
            deciding = Deciding(delivery, suite.dataset.name, _utc_now())
            dataset = delivery.availability.source(dataset)
            # Looked for before reading, where the source can, so a delivery
            # not there is never read, and what is found is kept even when it
            # cannot be read.
            looked = delivery.availability.look(dataset)
            if looked is not None:
                # Where it looked and what it found, until the read says more.
                snapshot = SourceInfo(
                    name=looked.looked_in, kind=SourceKind.FILE, files=looked.found
                )
                if (reason := delivery.availability.judge(looked)) is not None:
                    deciding.not_there(reason)
                    return undelivered(snapshot, None)
                deciding.there()
        with ExitStack() as held:
            try:
                # bind() reads nothing; entering its context reads the data.
                execution = held.enter_context(_bound(runtime, dataset, reading, log))
            except SourceError as exc:
                if delivery is not None and str(exc).startswith("where="):
                    # The adapter chose the rows; say it, not where=.
                    raise _about_adapter(exc, delivery) from exc
                if deciding is None or not _delivery_problem(deciding, exc, dataset):
                    raise
                return undelivered(snapshot, None)
            # Every run lists the columns it read, as the checks see them.
            snapshot = replace(execution.source, columns=columns_of(execution.schema))
            read_warnings = _unknown_columns(missing, execution.schema, suite.dataset)
            step = Step.COMPUTE
            if deciding is not None:
                held_rows, invalid = _counted(execution, missing)
                # A folder's layout columns come from names, not the files.
                added = (
                    frozenset(suite.dataset.partition_columns)
                    if isinstance(suite.dataset, Partitioned)
                    else frozenset()
                )
                deciding.read(execution.schema, held_rows, invalid, added)
                if deciding.failed:
                    completed = undelivered(snapshot, held_rows)
                    step = Step.CLEAN_UP
                    return completed
            invalid_values = execution.invalid_values
            # Planned once the read says which columns can hold invalid
            # values, since those make rows invalid.
            plan = marked_plan(
                plan_checks(
                    suite.checks,
                    failing_rows=failing_rows is not None,
                    limit=failing_rows.limit if failing_rows is not None else None,
                    failable=tuple(invalid_values),
                    where=selection,
                ),
                missing,
            )
            # Type errors are found once, here, so they read the same on
            # every runtime; the runtime is handed only well-typed keys.
            checked = typecheck.check_plan(plan, execution.schema)
            computed = checked.completed(execution.compute(checked.plan))
            read_warnings = (
                *read_warnings,
                *_invalid_values(
                    computed, execution.schema, invalid_values, suite.dataset
                ),
            )
            checks = tuple(
                _check_result(index, check, computed, suite, runtime, selection)
                for index, check in enumerate(suite.checks)
            )
            result = result_of(checks, snapshot, computed.row_count)

            # Transfer while the runtime still holds the same read. Failure
            # cannot undo completed check outcomes or replace earlier rows.
            if failing_rows is not None:
                log.step = Step.LOAD_FAILING_ROWS
                try:
                    rows = computed.failing_rows
                    captured = by_check_id(
                        suite.checks, None if rows is None else rows.materialize()
                    )
                    failing_rows._keep(run_id, captured)
                except Exception as exc:
                    error = stopped(Step.LOAD_FAILING_ROWS, exc)
                    result = replace(result, error=error)
                result = replace(result, finished_at=_utc_now())
            completed = result
            step = Step.CLEAN_UP
        return completed
    except Exception as exc:
        # Every attempt leaves a record, whatever was raised.
        error = stopped(step, exc)
        if completed is not None:
            # The checks were decided before cleaning up, so they stand. A
            # run has one error; a later failure is a warning.
            if completed.error is None:
                return replace(completed, error=error, finished_at=_utc_now())
            warnings = (*completed.warnings, error)
            return replace(completed, warnings=warnings, finished_at=_utc_now())
    # No check ran; the view retains any rows from its earlier run.
    checks = suite._declared_checks
    return result_of(checks, snapshot, error=error)


@contextmanager
def _bound(
    runtime: Runtime,
    dataset: Dataset,
    where: ir.Expr | None,
    log: engine_jobs.Log,
) -> Generator[Execution]:
    """Reads the suite's data, telling the log where the run is.

    The run reads while entering, computes inside, and cleans up while
    leaving, whether or not the checks fail.
    """
    log.step = Step.READ
    with runtime.bind(dataset, where=where) as execution:
        log.step = Step.COMPUTE
        try:
            yield execution
        finally:
            log.step = Step.CLEAN_UP


def _delivery_problem(deciding: Deciding, error: SourceError, dataset: Dataset) -> bool:
    """Decides a delivery from a read that failed, if the delivery is why.

    Not there, or there and not readable, is a finding about the delivery,
    with the reason the error gives: what arrived is why. Any other failure,
    such as a permission or a timeout, is not: the run could not look, and
    stops with the error.
    """
    message = str(error).strip().rstrip(".") or type(error).__name__
    given = reason_of(error)
    if isinstance(error, DatasetNotFoundError):
        kind = dataset.delivery_kind if isinstance(dataset, Deliverable) else "table"
        deciding.not_there(Finding(given or _NOT_THERE[kind], message))
    elif error_type_of(error) is ErrorType.INVALID_DATA:
        details = {k: v for k, v in details_of(error).items() if k != "http_status"}
        deciding.unreadable(Finding(given or "data_invalid", message, details))
    else:
        return False
    if cause_of(error) is not None:
        _logger.warning("Delivery: %s", message, exc_info=error)
    return True


# What is not there when a source says only that it is not, by what it holds.
_NOT_THERE = {
    "file": "file_missing",
    "folder": "folder_missing",
    "table": "table_missing",
}


def _about_adapter(error: SourceError, delivery: Delivery) -> SourceError:
    """Says a condition's error about the delivery's adapter, which chose the rows."""
    adapter = type(delivery.availability).__name__
    return SourceError(
        f"{adapter}{str(error).removeprefix('where=')}",
        error_type=error_type_of(error),
        helps=helps_of(error),
    )


def _unknown_columns(
    missing: Missing, schema: pa.Schema, dataset: Dataset
) -> tuple[ErrorInfo, ...]:
    """A warning for each column ``missing=`` names that the data does not have."""
    return tuple(
        ErrorInfo(
            Step.READ,
            ErrorType.INVALID_DEFINITION,
            type(dataset).__name__,
            f"missing= says what is missing in {name!r}, which "
            f"{dataset.name!r} does not have; check the column's name.",
            details={"column": name},
        )
        for name in missing.columns
        if name not in schema.names
    )


def _counted(
    execution: Execution, missing: Missing
) -> tuple[int, dict[str, tuple[int, int, str]]]:
    """Counts the delivery's rows, and the invalid values of each text column.

    A marker, such as ``"N/A"``, is missing, so it is never invalid.

    Raises:
        QuollaraError: If the runtime cannot count them.
    """
    invalid_values = execution.invalid_values
    plan = marked_plan(
        Plan(
            metrics={
                invalid_values_key(name): ir.count_where(ir.fails(ir.col(name)))
                for name in invalid_values
            }
        ),
        missing,
    )
    checked = typecheck.check_plan(plan, execution.schema)
    computed = checked.completed(execution.compute(checked.plan))
    if computed.errors:
        raise next(iter(computed.errors.values()))
    invalid = {
        name: (
            int(computed.values[invalid_values_key(name)]),
            computed.row_count,
            values.expected,
        )
        for name, values in invalid_values.items()
    }
    return computed.row_count, invalid


_logger = logging.getLogger(__name__)

_STOPPED = {
    Step.READ: "Could not read dataset {dataset!r}",
    Step.COMPUTE: "Could not compute the checks",
    Step.LOAD_FAILING_ROWS: "Could not load the failing rows",
    Step.CLEAN_UP: "Could not clean up after the checks",
}

_HELPS = {
    ErrorType.INVALID_DATA: "Fix the data and run again.",
    ErrorType.INVALID_DEFINITION: "Fix the definition and run again.",
    ErrorType.NOT_FOUND: "Check that it exists and that the name is right.",
    ErrorType.PERMISSION_DENIED: "Grant access and run again.",
    ErrorType.LIMIT_EXCEEDED: "Raise the limit, or check fewer rows with where=.",
    ErrorType.TIMED_OUT: "Raise the timeout, or check fewer rows with where=.",
    ErrorType.UNAVAILABLE: "Run again.",
    ErrorType.NOT_SUPPORTED: "Use a source and runtime that support it.",
    ErrorType.UNKNOWN: "",
}


def _error_info(
    step: Step, error: Exception, dataset: Dataset, runtime: Runtime
) -> ErrorInfo:
    """Records a run's failure, and logs it in full."""
    info = _recorded(
        step,
        _STOPPED[step].format(dataset=dataset.name),
        error,
        _raised_by(step, error, dataset, runtime),
        kept="The checks' results are kept." if step.checks_ran else "No check ran.",
    )
    _logger.warning("%s", info.message, exc_info=error)
    return info


def _recorded(
    step: Step, stopped: str, error: Exception, raised_by: str, *, kept: str = ""
) -> ErrorInfo:
    """Records a failure of a run or a check, in the same words."""
    error_type = error_type_of(error)
    cause = cause_of(error)
    # Quollara's messages are its own words. Others can quote the data, so
    # only their class is recorded, and the error itself is logged.
    if isinstance(error, QuollaraError):
        reason = str(error).strip().rstrip(".") or type(error).__name__
    else:
        reason = f"{raised_by} raised {cause}"
    # The raiser's own advice replaces the general one, so the message never
    # gives two different fixes.
    helps = helps_of(error)
    parts = [
        f"{stopped}: {reason}.",
        _HELPS[error_type] if helps is None else helps,
        "" if cause is None else "The full error is in the 'quollara' log.",
        kept,
    ]
    return ErrorInfo(
        step,
        error_type,
        raised_by,
        " ".join(part for part in parts if part),
        cause=cause,
        engine_code=engine_code_of(error),
        details=details_of(error),
    )


def _invalid_values(
    computed: ComputeResult,
    schema: pa.Schema,
    invalid_values: Mapping[str, InvalidValues],
    dataset: Dataset,
) -> tuple[ErrorInfo, ...]:
    """Records each column with invalid values, with how many, in data order.

    The counts say it all, and never quote a value, so nothing is logged.
    """
    warnings = []
    for name in sorted(invalid_values, key=_position_in(schema)):
        invalid = computed.values.get(invalid_values_key(name))
        if not invalid:
            continue
        rows, values = computed.row_count, invalid_values[name]
        verb = "is" if invalid == 1 else "are"
        helps = values.helps or _HELPS[ErrorType.INVALID_DATA]
        warnings.append(
            ErrorInfo(
                Step.READ,
                ErrorType.INVALID_DATA,
                type(dataset).__name__,
                f"{invalid} of {rows} values in {name} {verb} not "
                f"{values.expected}. {helps}",
                details={
                    "column": name,
                    "invalid": invalid,
                    "values": rows,
                    "expected": values.expected,
                },
            )
        )
    return tuple(warnings)


def _position_in(schema: pa.Schema) -> Callable[[str], int]:
    names = schema.names
    return lambda name: names.index(name) if name in names else len(names)


def _raised_by(
    step: Step, error: BaseException, dataset: Dataset, runtime: Runtime
) -> str:
    """Returns the class of the part that raised an error, as the user wrote it.

    The frame nearest to where the original error was raised decides: one in
    the dataset's or runtime's own code, or in Quollara's sources, file
    readers or runtimes. Otherwise a column the source could not read is the
    dataset's, and anything else the part the run was using.
    """
    if isinstance(error, SuiteDefinitionError):
        return "Suite"
    for frame in _frames(error):
        owner = frame.f_locals.get("self")
        module = str(frame.f_globals.get("__name__", ""))
        if owner is dataset or module.startswith(_SOURCE_MODULES):
            return type(dataset).__name__
        if owner is runtime or module.startswith(_RUNTIME_MODULES):
            return type(runtime).__name__
    if any(isinstance(link, SourceError) for link in causes(error)):
        return type(dataset).__name__
    # The runtime computes and loads rows, and refuses what it cannot read;
    # the dataset reads and cleans up.
    uses_runtime = step in (Step.COMPUTE, Step.LOAD_FAILING_ROWS)
    if uses_runtime or isinstance(error, UnsupportedDatasetError):
        return type(runtime).__name__
    return type(dataset).__name__


_SOURCE_MODULES = ("quollara.sources.", "quollara.formats.")
_RUNTIME_MODULES = ("quollara.runtimes.",)


def _frames(error: BaseException) -> Iterator[FrameType]:
    """Yields the frames an error passed through, nearest its origin first."""
    for link in reversed(list(causes(error))):
        frames = []
        trace = link.__traceback__
        while trace is not None:
            frames.append(trace.tb_frame)
            trace = trace.tb_next
        yield from reversed(frames)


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
        if isinstance(node, ir.ARITHMETIC):
            name = type(node).__name__.lower()
            raise SuiteDefinitionError(
                f"where=: {name} cannot choose the rows to check, since "
                "arithmetic can fail on a row (an overflow, a division by "
                "zero), and a row where it fails can be neither kept nor left "
                "out; use it in a check"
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


def _definition(
    check: Rule, index: int, check_id: str, missing: Missing
) -> CheckDefinition:
    try:
        return record_definition(check, missing)
    except SuiteDefinitionError as exc:
        raise SuiteDefinitionError(
            f"checks[{index}] ({check_id}): {exc}",
            error_type=ErrorType.INVALID_DEFINITION,
        ) from exc


def _require_text(value: object, what: str) -> None:
    """Refuses a name that the run record cannot hold.

    Raises:
        TypeError: If ``value`` is not text.
        ValueError: If ``value`` is empty.
    """
    if not isinstance(value, str):
        raise TypeError(f"{what} must be text, got {type(value).__name__}")
    if not value:
        raise ValueError(f"{what} must be a non-empty string")


def _defined_id(check: Rule, index: int) -> str:
    try:
        check.describe()
        check_id = check.check_id
    except Exception as exc:
        raise SuiteDefinitionError(
            f"checks[{index}] ({check.rule_type}) could not be defined: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(check_id, str) or not check_id:
        raise SuiteDefinitionError(
            f"checks[{index}] ({check.rule_type}): its ID must be non-empty "
            f"text, got {check_id!r}; give it a name= that is text"
        )
    return check_id


def _check_description(check: Rule, index: int, check_id: str) -> None:
    # An author's description is shown as written, so it must say something.
    text = check.description
    if text is None or (isinstance(text, str) and text.strip()):
        return
    raise SuiteDefinitionError(
        f"checks[{index}] ({check_id}): description must be non-empty text, "
        f"got {text!r}"
    )


def _check_result(
    index: int,
    check: Rule,
    computed: ComputeResult,
    suite: Suite,
    runtime: Runtime,
    selection: ir.Expr | None,
) -> CheckResult:
    initial = suite._declared_checks[index]
    keys = CheckKeys(index)
    declared = check.metrics()
    metric_keys = {
        name: keys.metric(name)
        for name, metric in declared.items()
        if not isinstance(metric, ir.CountInvalid)
    }
    # A check has one error, as a run has: the first of its keys', in the
    # order they decide it.
    for key in keys.deciding(check):
        if (problem := computed.errors.get(key)) is None:
            continue
        stopped = (
            "Could not find the check's failing rows"
            if key == keys.failing_rows
            else "Could not compute the check"
        )
        raised_by = _raised_by(Step.COMPUTE, problem, suite.dataset, runtime)
        info = _check_error(check, Step.COMPUTE, stopped, problem, raised_by)
        return _errored(initial, info)

    # Rows its where= fails on are among those it applies to, and invalid,
    # as are those its expressions fail on.
    invalid_where = computed.values.get(keys.invalid_where, 0)
    invalid = computed.values.get(keys.invalid, 0) + invalid_where
    invalid_columns = tuple(
        name
        for name in ir.referenced_columns(
            *row_expressions(check), *_where_of(check), *_where_of(selection)
        )
        if computed.values.get(keys.invalid_column(name))
        or computed.values.get(keys.invalid_where_column(name))
    )
    values = {
        name: computed.values[metric_keys[name]] if name in metric_keys else invalid
        for name in declared
    }
    rule = type(check).__name__
    try:
        outcome = check.evaluate(values)
    except Exception as exc:
        # A Quollara error is in its author's words. Any other is said by its
        # class alone, since its message can quote the data.
        failure = exc
        if not isinstance(failure, QuollaraError):
            failure = QuollaraError(f"{rule}.evaluate raised {type(exc).__name__}")
            failure.__cause__ = exc
        return _errored(initial, _undecided(check, failure))
    if not isinstance(outcome, Outcome):
        failure = QuollaraError(
            f"{rule}.evaluate returned {type(outcome).__name__}, not an Outcome",
            error_type=ErrorType.INVALID_DEFINITION,
        )
        return _errored(initial, _undecided(check, failure))

    # Every row the check applies to is in exactly one count.
    applies_to = invalid_where + (
        computed.row_count if check.where is None else computed.values[keys.applies_to]
    )
    passing = None
    if outcome.failing is not None and outcome.skipped is not None:
        passing = applies_to - outcome.failing - outcome.skipped - invalid
        if passing < 0:
            valid = " valid rows" if invalid else ""
            failure = QuollaraError(
                f"{rule} counted {outcome.failing} failing and {outcome.skipped} "
                f"skipped rows, more than the {applies_to - invalid}{valid} the "
                "check applies to",
                error_type=ErrorType.INVALID_DEFINITION,
            )
            return _errored(initial, _undecided(check, failure))
    return replace(
        initial,
        status=Status.PASSED if outcome.passed else _violation(check.severity),
        stopped_by=None,
        observed=outcome.observed,
        unit=outcome.unit,
        required=outcome.required,
        applies_to=applies_to,
        passing=passing,
        failing=outcome.failing,
        skipped=outcome.skipped,
        invalid=invalid,
        missing_columns=outcome.missing_columns,
        invalid_columns=invalid_columns,
        message=outcome.message,
    )


def _where_of(owner: Rule | ir.Expr | None) -> tuple[ir.Expr, ...]:
    where = owner.where if isinstance(owner, Rule) else owner
    return () if where is None else (where,)


def _violation(severity: Severity) -> Status:
    match severity:
        case Severity.ERROR:
            return Status.FAILED
        case Severity.WARN:
            return Status.WARNED
        case _:
            assert_never(severity)


def _not_run(check: Rule, definition: CheckDefinition) -> CheckResult:
    stated = statement(check)
    return CheckResult(
        definition=definition,
        check_id=check.check_id,
        rule_type=check.rule_type,
        description=check.description or stated,
        columns=columns_read(check),
        severity=check.severity,
        status=Status.NOT_RUN,
        statement=stated,
        stopped_by="run",
    )


def _undecided(check: Rule, failure: QuollaraError) -> ErrorInfo:
    """Records why a check's rule could not decide; the rule raised it."""
    stopped = "Could not decide the check"
    return _check_error(check, Step.DECIDE, stopped, failure, type(check).__name__)


def _check_error(
    check: Rule, step: Step, stopped: str, failure: QuollaraError, raised_by: str
) -> ErrorInfo:
    """Records a check's failure, and logs it if it came from elsewhere."""
    info = _recorded(step, stopped, failure, raised_by)
    # Quollara's own findings are whole in the record; another error's text
    # and traceback are only in the log.
    if info.cause is not None:
        _logger.warning("Check %r: %s", check.check_id, info.message, exc_info=failure)
    return info


def _errored(initial: CheckResult, error: ErrorInfo) -> CheckResult:
    return replace(initial, status=Status.ERROR, error=error, stopped_by=None)
