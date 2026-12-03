import dataclasses
import hashlib
import json
import logging
import os
import uuid
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

import pyarrow as pa
import pyarrow.compute as pc
import pytest
from support.archives import archive_bytes
from support.datasets import CountingDataset, NameOnlyDataset
from support.runtime import RecordingRuntime
from support.sql import SQLiteDataset, SQLiteRuntime
from support.text_report import section

import quollara as qa
from quollara import ChecksFailedError, RunResult, Severity, Status, Suite, run
from quollara import __version__ as version
from quollara.core import engine_jobs, ir, reasons, record, typecheck
from quollara.core.dataset import Dataset, Snapshot, SnapshotDataset, take_snapshot
from quollara.core.delivery import Looked
from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
    UnsupportedDatasetError,
)
from quollara.core.parse import Declared
from quollara.core.result import (
    CheckResult,
    ErrorInfo,
    FingerprintCovers,
    FingerprintKind,
    SourceFile,
    SourceInfo,
    Step,
)
from quollara.core.rule import Outcome, Requirement, Rule, Unit
from quollara.core.runtime import (
    ComputeResult,
    Execution,
    InvalidValues,
    Plan,
    Runtime,
)
from quollara.core.sql import SqlInvalidValues
from quollara.rules import Absent, Between, NotNull, Satisfies
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import InMemory

LICENCES_WITH_PHONES = qa.sources.InMemory(
    {
        "Licence No.": ["B02-1", None, "B02-3", None, "B02-5"],
        "Business Phone": ["416-555-0100", None, None, "416-555-0199", None],
        "Ward": [5, 25, None, 7, 3],
    },
    name="licences",
)


@dataclass(frozen=True)
class IllTypedCondition(Rule):
    """A custom rule whose failing-row condition is not boolean."""

    rule_type: ClassVar[str] = "ill_typed_condition"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome(passed=True)

    def describe(self) -> str:
        return "always passes"

    def failing_rows(self) -> ir.Expr:
        return ir.col("Ward")


def run_capturing(
    *checks: Rule, failures: qa.FailingRows, dataset: Dataset = LICENCES_WITH_PHONES
) -> qa.RunResult:
    suite = qa.Suite("business_licences", dataset=dataset, checks=checks)
    return qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)


class UnavailableDataset:
    """Dataset whose snapshot fails."""

    @property
    def name(self) -> str:
        return "failing"

    def snapshot(self) -> Snapshot:
        raise OSError("disk unavailable")


LICENCES = InMemory(
    {
        "Licence No.": ["B02-4741962", None, "B02-4807677", "B02-4810001"],
        "Ward": [5, 25, None, 6],
    },
    name="licences",
)


STARTED = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)


FINISHED = STARTED + timedelta(seconds=2)


@dataclass(frozen=True)
class Exploding(Rule):
    """A rule whose evaluate() fails on the data."""

    rule_type: ClassVar[str] = "exploding"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        raise KeyError("missing")

    def describe(self) -> str:
        return "always explodes"


@dataclass(frozen=True)
class NotAnOutcome(Exploding):
    """A rule whose evaluate() returns the wrong type."""

    rule_type: ClassVar[str] = "not_an_outcome"
    revision: ClassVar[int] = 1

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return True  # type: ignore[return-value]


@dataclass(frozen=True)
class Contradicting(Exploding):
    """A rule whose evaluate() claims a pass that its own range refutes."""

    rule_type: ClassVar[str] = "contradicting"
    revision: ClassVar[int] = 1

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome(passed=True, observed=0.5, required=Requirement(minimum=0.85))


@dataclass(frozen=True)
class Leaking(Exploding):
    """A rule whose evaluate() fails with a value from the data in its message."""

    rule_type: ClassVar[str] = "leaking"
    revision: ClassVar[int] = 1

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        raise ValueError(f"licence {values['rows']} of A12-3456 has no ward")


@dataclass(frozen=True)
class Refusing(Exploding):
    """A rule whose evaluate() raises a Quollara error in its own words."""

    rule_type: ClassVar[str] = "refusing"
    revision: ClassVar[int] = 1

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        raise QuollaraError(
            "the licences have no issue dates",
            error_type=ErrorType.INVALID_DATA,
            helps="Load the issue dates first.",
        )


@dataclass(frozen=True)
class TwoMissing(Rule):
    """A custom rule whose two metrics read two different missing columns."""

    rule_type: ClassVar[str] = "two_missing"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"a": ir.count(ir.col("Phone")), "b": ir.count(ir.col("Fax"))}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome(passed=True)

    def describe(self) -> str:
        return "phone and fax are counted"


NOT_FOUND = "Check the names against the data's columns."
FIX_DEFINITION = "Fix the definition and run again."
LOGGED = "The full error is in the 'quollara' log."


def computing(
    reason: str, error_type: ErrorType = ErrorType.NOT_FOUND, *, helps: str = NOT_FOUND
) -> ErrorInfo:
    """The error of a check whose values Polars could not compute, as the run says."""
    message = f"Could not compute the check: {reason}. {helps}"
    return ErrorInfo(Step.COMPUTE, error_type, "PolarsRuntime", message)


@dataclass(frozen=True)
class MissingWardLimit(Rule):
    """A custom rule that permits at most two missing ward values."""

    rule_type: ClassVar[str] = "missing_ward_limit"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"missing": ir.count_where(self.failing_rows())}

    def failing_rows(self) -> ir.Expr:
        return ir.col("Ward").is_null()

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        missing = values["missing"]
        return Outcome.within(
            missing, maximum=2, unit=Unit.COUNT, failing=missing, skipped=0
        )

    def describe(self) -> str:
        return "at most two ward values are missing"


@dataclass(frozen=True)
class SkipsMissingWards(Exploding):
    """A custom rule that skips the rows whose ward is missing, and says so."""

    rule_type: ClassVar[str] = "skips_missing_wards"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"missing": ir.count_where(ir.col("Ward").is_null())}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        missing = values["missing"]
        return Outcome.passed_if(
            True,
            failing=0,
            skipped=missing,
            missing_columns=["Ward"] if missing else [],
        )


class FailingDataset:
    """Dataset whose snapshot raises the given exception."""

    def __init__(self, error: BaseException) -> None:
        self.error = error

    @property
    def name(self) -> str:
        return "failing"

    def snapshot(self) -> Snapshot:
        raise self.error


class DeclaredColumns:
    """Dataset read as text, with types declared for some columns."""

    name = "orders"

    def __init__(self, *names: str) -> None:
        self.names = names

    def snapshot(self) -> Snapshot:
        table = pa.table(
            {
                "order_id": ["1", "2", "3"],
                "quantity": ["1", "?", None],
                "shipped": ["?", "?", "2026-10-29"],
            }
        )
        types: dict[str, pa.DataType] = {
            "order_id": pa.int64(),
            "quantity": pa.int64(),
            "shipped": pa.date32(),
        }
        declared = {
            name: Declared(types[name], helps="List it in missing=.")
            for name in self.names
        }
        return Snapshot(
            table, SourceInfo(name="orders.csv", taken_at=STARTED), declared
        )


class SnapshotRefusing:
    """Runtime that accepts no dataset, so it reads none."""

    name = "refusing"

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        raise UnsupportedDatasetError("refusing reads no snapshots")


class FailingRuntime:
    """Runtime that takes a snapshot, then fails as a whole."""

    name = "failing"

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error or ExecutionError("out of memory")

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        if not isinstance(dataset, SnapshotDataset):
            raise UnsupportedDatasetError("failing reads snapshots only")
        return self._read(dataset)

    @contextmanager
    def _read(self, dataset: SnapshotDataset) -> Iterator[Execution]:
        snapshot = take_snapshot(dataset)
        yield FailingExecution(snapshot.info, snapshot.table.schema, self.error)


@dataclass(frozen=True)
class FailingExecution:
    """An execution that fails as a whole, after its snapshot was taken."""

    source: SourceInfo
    schema: pa.Schema
    error: Exception
    invalid_values: Mapping[str, InvalidValues] = dataclasses.field(
        default_factory=dict
    )

    def compute(self, plan: Plan) -> ComputeResult:
        raise self.error


@pytest.fixture
def mock_clock() -> Iterator[MagicMock]:
    with patch("quollara.api._utc_now", autospec=True) as clock:
        clock.side_effect = [STARTED, FINISHED]
        yield clock


def run_checks(
    *checks: Rule, dataset: Dataset = LICENCES, runtime: Runtime | None = None
) -> RunResult:
    suite = Suite("business_licences", dataset=dataset, checks=checks)
    return run(suite, runtime=PolarsRuntime() if runtime is None else runtime)


ORDERS = InMemory({"quantity": [1, 2], "status": ["paid", "lost"]}, name="orders")


ORDER_TABLE = pa.table(
    {
        "order_id": [1, 2, 3, 4, 5, 6, 7, 8],
        "status": ["paid", "paid", "paid", "new", "new", None, "cancelled", "paid"],
        "amount": [25.0, None, 0.0, None, 12.0, None, None, 40.0],
        "sku": ["A", "B", "A", "A", None, "B", "C", "B"],
    }
)


PAID = ir.col("status").eq("paid")


# The rows a filter on status == "paid" keeps; a missing status is left out.
PAID_ORDERS = ORDER_TABLE.filter(pc.equal(ORDER_TABLE["status"], pa.scalar("paid")))


def run_on_orders(*checks: Rule, data: pa.Table = ORDER_TABLE) -> qa.RunResult:
    dataset = qa.sources.InMemory(data, name="orders")
    return qa.run(
        qa.Suite("orders", dataset=dataset, checks=checks), runtime=PolarsRuntime()
    )


@dataclass(frozen=True)
class AmountsAboveZero(Rule):
    """A custom rule: where= needs nothing of it."""

    rule_type: ClassVar[str] = "amounts_above_zero"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {
            "bad": ir.count_where(ir.col("amount").le(0)),
            "missing": ir.count_where(ir.col("amount").is_null()),
        }

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        bad = values["bad"]
        # A missing amount is neither above zero nor not: it is skipped.
        missing = values["missing"]
        return Outcome.within(
            bad,
            maximum=0,
            unit=Unit.COUNT,
            failing=bad,
            skipped=missing,
            missing_columns=["amount"] if missing else [],
        )

    def describe(self) -> str:
        return "amount is above zero"


@dataclass(frozen=True)
class AtMostRows(Rule):
    """A custom rule that decides from an aggregate, judging no row."""

    rule_type: ClassVar[str] = "at_most_rows"
    revision: ClassVar[int] = 1
    limit: int = 500

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.within(values["rows"], maximum=self.limit, unit=Unit.COUNT)

    def describe(self) -> str:
        return f"at most {self.limit} rows"


@dataclass(frozen=True)
class OverCounting(Rule):
    """A custom rule whose counts are more than the rows it applies to."""

    rule_type: ClassVar[str] = "over_counting"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.passed_if(False, failing=5, skipped=3, missing_columns=["Ward"])

    def describe(self) -> str:
        return "counts too many rows"


def counts(check: CheckResult) -> tuple[int | None, ...]:
    return (check.applies_to, check.passing, check.failing, check.skipped)


class SendingRuntime:
    """Polars, sending engine work at each step, as an engine's adapter does.

    It reads a little before and after the data, computes, transfers the
    failing rows, and drops what it held; each sends one piece of work.
    """

    name = "sending"

    def __init__(self, fail: str | None = None) -> None:
        self.fail = fail

    @contextmanager
    def bind(self, dataset: Dataset, where: ir.Expr | None = None) -> Iterator[Any]:
        engine_jobs.sent("metadata")
        try:
            if self.fail == "read":
                raise SourceError("the table is gone", error_type=ErrorType.NOT_FOUND)
            with PolarsRuntime().bind(dataset, where) as execution:
                yield SendingExecution(execution, self.fail)
        finally:
            engine_jobs.sent("drop")


class SendingExecution:
    def __init__(self, execution: Execution, fail: str | None) -> None:
        self.execution = execution
        self.fail = fail
        self.source = execution.source
        self.schema = execution.schema
        self.invalid_values = execution.invalid_values

    def compute(self, plan: Plan) -> ComputeResult:
        engine_jobs.sent("checks")
        if self.fail == "compute":
            raise ExecutionError("out of memory")
        computed = self.execution.compute(plan)
        rows = computed.failing_rows
        sending = None if rows is None else SendingRows(rows)
        return dataclasses.replace(computed, failing_rows=sending)


class SendingRows:
    def __init__(self, rows: Any) -> None:
        self.rows = rows
        self.counts = rows.counts

    def materialize(self) -> Any:
        engine_jobs.sent("failing rows")
        return self.rows.materialize()


class TestRun:
    def test_mutated_nested_declarations_stop_before_binding_and_keep_original_metadata(
        self,
    ) -> None:
        @dataclass(frozen=True)
        class MutableRule(AtMostRows):
            revision: ClassVar[int] = 1
            thresholds: list[int] = dataclasses.field(default_factory=lambda: [1])

            def evaluate(self, values: Mapping[str, Any]) -> Outcome:
                return Outcome.within(values["rows"], maximum=self.thresholds[0])

        dataset = CountingDataset({"quantity": [1, 2]})
        rule = MutableRule()
        suite = Suite("orders", dataset=dataset, checks=[rule])
        before = run(suite, runtime=PolarsRuntime())
        assert before.status is Status.FAILED
        assert dataset.snapshots == 1
        rule.thresholds[0] = 10
        runtime = RecordingRuntime()
        after = run(suite, runtime=runtime)
        assert dataset.snapshots == 1
        assert runtime.plans == []
        assert after.status is Status.ERROR
        assert after.error is not None
        assert (after.error.type, after.error.step, after.error.raised_by) == (
            ErrorType.INVALID_DEFINITION,
            Step.COMPUTE,
            "Suite",
        )
        assert after.checks[0].status is Status.NOT_RUN
        assert after.row_count is None
        assert after.checks[0].definition == before.checks[0].definition
        assert after.suite_version == before.suite_version
        assert after.error.cause is None
        assert after.error.message == (
            "Could not compute the checks: check 'at_most_rows' changed after the "
            "suite was created. Create the suite again after changing a check. "
            "No check ran."
        )
        # An explicitly new suite captures the changed declaration and can run.
        revised = run(
            Suite("orders", dataset=dataset, checks=[rule]), runtime=PolarsRuntime()
        )
        assert revised.status is Status.PASSED
        assert revised.suite_version != before.suite_version

    @pytest.mark.parametrize(
        "stage", ["read", "compute", "decide", "capture", "cleanup"]
    )
    def test_definition_metadata_survives_every_failure_stage(self, stage: str) -> None:
        from support.definitions import not_null_definition, suite_version_of

        dataset = SQLiteDataset(pa.table({"quantity": [None, 150]}))
        check = NotNull("quantity")
        if stage == "cleanup":
            dataset.release_error = ExecutionError("cleanup failed")
        suite = Suite("orders", dataset=dataset, checks=[check])
        if stage == "read":
            suite = Suite("orders", dataset=FailingDataset(OSError()), checks=[check])
            result = run(suite, runtime=PolarsRuntime())
        elif stage == "compute":
            suite = dataclasses.replace(suite, dataset=InMemory({"quantity": [150]}))
            result = run(suite, runtime=FailingRuntime())
        elif stage == "decide":
            with patch.object(
                NotNull, "evaluate", autospec=True, side_effect=ValueError("private")
            ):
                result = run(suite, runtime=SQLiteRuntime())
        elif stage == "capture":
            with patch.object(
                dataset.relation,
                "fetch",
                autospec=True,
                side_effect=ConnectionError("private"),
            ):
                result = run(
                    suite, runtime=SQLiteRuntime(), failing_rows=qa.FailingRows()
                )
        else:
            result = run(suite, runtime=SQLiteRuntime())
        assert result.status is Status.ERROR
        stopped = result.checks[0].error if stage == "decide" else result.error
        assert stopped is not None
        assert (
            stopped.step
            is {
                "read": Step.READ,
                "compute": Step.COMPUTE,
                "decide": Step.DECIDE,
                "capture": Step.LOAD_FAILING_ROWS,
                "cleanup": Step.CLEAN_UP,
            }[stage]
        )
        assert result.checks[0].check_version == not_null_definition()["check_version"]
        assert result.to_dict()["check_definitions"] == [not_null_definition()]
        assert result.suite_version == suite_version_of(
            [("not_null:quantity", not_null_definition()["check_version"])]
        )
        qa.records.validate(result.to_dict())

    def test_suite_identity_ignores_order_name_data_and_selection_but_keeps_ids(
        self,
    ) -> None:
        first = run_checks(NotNull("Ward"), Between("Ward", 1, 25))
        suite = Suite(
            "renamed",
            dataset=InMemory({"Ward": [1, 3]}),
            checks=[Between("Ward", 1, 25), NotNull("Ward")],
            where=ir.col("Ward").gt(1),
        )
        second = run(suite, runtime=PolarsRuntime())
        assert first.suite_version == second.suite_version
        third = run(
            dataclasses.replace(suite, checks=[NotNull("Ward", name="renamed")]),
            runtime=PolarsRuntime(),
        )
        assert first.checks[0].check_version == third.checks[0].check_version
        assert first.suite_version != third.suite_version

    @pytest.mark.parametrize("release_fails", [False, True])
    def test_failed_transfer_keeps_completed_checks_and_previous_rows(
        self, release_fails: bool
    ) -> None:
        failures = qa.FailingRows()
        previous = run_capturing(qa.rules.NotNull("Ward"), failures=failures)
        dataset = SQLiteDataset(pa.table({"n": [None, 1]}))
        if release_fails:
            dataset.release_error = ExecutionError("release failed")
        suite = qa.Suite(
            "numbers",
            dataset=dataset,
            checks=[
                qa.rules.NotNull("n", mostly=0.5),
                qa.rules.NotNull("n", name="strict"),
            ],
        )
        with patch.object(
            dataset.relation,
            "fetch",
            autospec=True,
            side_effect=ConnectionError("private value"),
        ):
            result = qa.run(suite, runtime=SQLiteRuntime(), failing_rows=failures)

        assert [check.status for check in result.checks] == [
            Status.PASSED,
            Status.FAILED,
        ]
        assert [check.failing for check in result.checks] == [1, 1]
        assert all(check.error is None for check in result.checks)
        assert result.status is Status.ERROR
        message = (
            "Could not load the failing rows: SQLite could not send them "
            "(ConnectionError). Run again. The full error is in the 'quollara' "
            "log. The checks' results are kept."
        )
        assert result.error == ErrorInfo(
            Step.LOAD_FAILING_ROWS,
            ErrorType.UNAVAILABLE,
            "SQLiteRuntime",
            message,
            cause="ConnectionError",
        )
        assert result.warnings == (
            (
                ErrorInfo(
                    Step.CLEAN_UP,
                    ErrorType.UNKNOWN,
                    "SQLiteDataset",
                    "Could not clean up after the checks: release failed. The "
                    "checks' results are kept.",
                ),
            )
            if release_fails
            else ()
        )
        assert "private value" not in json.dumps(result.to_dict())
        assert failures.run_id == previous.run_id
        assert failures.for_check("not_null:Ward")["Ward"].to_pylist() == [None]
        assert not dataset.relation.held
        with pytest.raises(ChecksFailedError, match="Could not load the failing rows"):
            result.raise_for_failures()
        assert result.to_dict()["run"]["error"]["message"] == message
        assert section(qa.report.to_text(result, width=2000), "Run")["Error"] == message
        assert qa.report.to_html(result).count(escape(message)) == 1

    def test_transfer_finishes_before_release_and_is_included_in_duration(self) -> None:
        dataset = SQLiteDataset(pa.table({"n": [None, 1]}))
        dataset.release_error = ExecutionError("release failed")
        failures = qa.FailingRows()
        suite = qa.Suite("numbers", dataset=dataset, checks=[qa.rules.NotNull("n")])
        now = STARTED
        fetch = dataset.relation.fetch

        def delayed_fetch(query: Any) -> pa.Table:
            nonlocal now
            assert dataset.relation.held
            rows = fetch(query)
            now += timedelta(seconds=7)
            return rows

        with (
            patch.object(
                dataset.relation, "fetch", autospec=True, side_effect=delayed_fetch
            ),
            patch("quollara.api._utc_now", autospec=True, side_effect=lambda: now),
        ):
            result = qa.run(suite, runtime=SQLiteRuntime(), failing_rows=failures)

        assert result.error is not None
        assert result.error.message == (
            "Could not clean up after the checks: release failed. The checks' "
            "results are kept."
        )
        assert result.checks[0].status is Status.FAILED
        assert result.duration == timedelta(seconds=7)
        assert failures.run_id == result.run_id
        assert failures.for_check("not_null:n")["n"].to_pylist() == [None]
        assert not dataset.relation.held

    @pytest.mark.parametrize(
        ("error", "reason", "cause"),
        [
            (ExecutionError("could not end the read"), "could not end the read.", None),
            (
                SourceError("could not drop the working table"),
                "could not drop the working table.",
                None,
            ),
            (
                RuntimeError("socket closed"),
                "SQLiteDataset raised RuntimeError. The full error is in the "
                "'quollara' log.",
                "RuntimeError",
            ),
        ],
        ids=["execution error", "source error", "unexpected error"],
    )
    def test_a_failure_while_cleaning_up_keeps_the_decided_checks(
        self, error: Exception, reason: str, cause: str | None
    ) -> None:
        dataset = SQLiteDataset(pa.table({"n": [None, 1]}))
        dataset.release_error = error
        failures = qa.FailingRows()
        suite = qa.Suite("numbers", dataset=dataset, checks=[qa.rules.NotNull("n")])

        result = qa.run(suite, runtime=SQLiteRuntime(), failing_rows=failures)

        assert result.error == ErrorInfo(
            Step.CLEAN_UP,
            ErrorType.UNKNOWN,
            "SQLiteDataset",
            f"Could not clean up after the checks: {reason} The checks' results "
            "are kept.",
            cause=cause,
        )
        assert result.check("not_null:n").status is Status.FAILED
        assert (result.row_count, result.check("not_null:n").failing) == (2, 1)
        assert failures.run_id == result.run_id
        assert "socket closed" not in json.dumps(result.to_dict())

    def test_an_unexpected_error_while_computing_is_recorded(self) -> None:
        result = run_checks(NotNull("Ward"), runtime=FailingRuntime(KeyError("x")))

        assert result.error == ErrorInfo(
            Step.COMPUTE,
            ErrorType.UNKNOWN,
            "FailingRuntime",
            "Could not compute the checks: FailingRuntime raised KeyError. "
            "The full error is in the 'quollara' log. No check ran.",
            cause="KeyError",
        )
        assert result.check("not_null:Ward").status is Status.NOT_RUN

    @pytest.mark.parametrize(
        ("error", "error_type", "helps"),
        [
            (
                FileNotFoundError("orders.csv"),
                ErrorType.NOT_FOUND,
                "Check that it exists and that the name is right. ",
            ),
            (
                PermissionError(),
                ErrorType.PERMISSION_DENIED,
                "Grant access and run again. ",
            ),
            (
                TimeoutError(),
                ErrorType.TIMED_OUT,
                "Raise the timeout, or check fewer rows with where=. ",
            ),
            (ConnectionResetError(), ErrorType.UNAVAILABLE, "Run again. "),
            (
                MemoryError(),
                ErrorType.LIMIT_EXCEEDED,
                "Raise the limit, or check fewer rows with where=. ",
            ),
            (OSError("disk unavailable"), ErrorType.UNKNOWN, ""),
        ],
        ids=str,
    )
    def test_the_message_says_what_helps_for_what_went_wrong(
        self, error: Exception, error_type: ErrorType, helps: str
    ) -> None:
        result = run_checks(NotNull("Ward"), dataset=FailingDataset(error))

        cause = type(error).__name__
        assert result.error is not None
        assert result.error.type is error_type
        assert result.error.message == (
            f"Could not read dataset 'failing': FailingDataset raised {cause}. "
            f"{helps}The full error is in the 'quollara' log. No check ran."
        )

    def test_a_definition_that_cannot_work_says_to_fix_it(self) -> None:
        error = SourceError(
            "member applies to CKAN file resources only",
            error_type=ErrorType.INVALID_DEFINITION,
        )

        result = run_checks(NotNull("Ward"), dataset=FailingDataset(error))

        assert result.error is not None
        assert result.error.type is ErrorType.INVALID_DEFINITION
        assert result.error.message == (
            "Could not read dataset 'failing': member applies to CKAN file "
            "resources only. Fix the definition and run again. No check ran."
        )

    def test_the_raisers_advice_replaces_the_general_one(self) -> None:
        error = SourceError(
            "ZIP archive has 2 file members: 'a.csv', 'b.csv'",
            error_type=ErrorType.INVALID_DEFINITION,
            helps="Select one with member=.",
        )

        result = run_checks(NotNull("Ward"), dataset=FailingDataset(error))

        assert result.error is not None
        assert result.error.message == (
            "Could not read dataset 'failing': ZIP archive has 2 file members: "
            "'a.csv', 'b.csv'. Select one with member=. No check ran."
        )

    def test_the_raisers_code_and_facts_are_recorded(self) -> None:
        cause = SourceError(
            "HTTP 404", engine_code="Not Found Error", details={"http_status": 404}
        )
        error = SourceError(
            "resource 'abc' was not found",
            error_type=ErrorType.NOT_FOUND,
            details={"resource": "abc"},
        )
        error.__cause__ = cause

        result = run_checks(NotNull("Ward"), dataset=FailingDataset(error))

        assert result.error is not None
        assert (result.error.engine_code, dict(result.error.details)) == (
            "Not Found Error",
            {"http_status": 404, "resource": "abc"},
        )
        recorded = result.to_dict()["run"]["error"]
        assert (recorded["engine_code"], recorded["details"]) == (
            "Not Found Error",
            {"http_status": 404, "resource": "abc"},
        )

    def test_an_interrupt_is_not_recorded_but_raised(self) -> None:
        with pytest.raises(KeyboardInterrupt):
            run_checks(NotNull("Ward"), dataset=FailingDataset(KeyboardInterrupt()))

    def test_every_error_and_warning_is_logged_in_full(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        dataset = SQLiteDataset(pa.table({"n": [None, 1]}))
        dataset.release_error = RuntimeError("socket closed")
        suite = qa.Suite("numbers", dataset=dataset, checks=[qa.rules.NotNull("n")])

        with (
            patch.object(
                dataset.relation,
                "fetch",
                autospec=True,
                side_effect=ConnectionError("private value"),
            ),
            caplog.at_level(logging.WARNING, logger="quollara"),
        ):
            result = qa.run(
                suite, runtime=SQLiteRuntime(), failing_rows=qa.FailingRows()
            )

        assert result.error is not None
        assert [(r.name, r.levelno, r.getMessage()) for r in caplog.records] == [
            ("quollara.api", logging.WARNING, result.error.message),
            ("quollara.api", logging.WARNING, result.warnings[0].message),
        ]
        # The records are formatted here, not read from caplog.text: PySpark
        # puts its JSON formatter on pytest's handlers once a Spark test runs.
        logged = "\n".join(logging.Formatter().format(r) for r in caplog.records)
        assert "ConnectionError: private value" in logged
        assert "RuntimeError: socket closed" in logged

    def test_one_overflowing_rule_preserves_other_rule_outcomes(self) -> None:
        failures = qa.FailingRows()
        result = qa.run(
            qa.Suite(
                "integer overflow",
                dataset=qa.sources.InMemory(
                    {"a": [2**63 - 1, 0], "name": [None, "ok"]}
                ),
                checks=[
                    qa.rules.Satisfies((ir.col("a") + 1).gt(0), name="sum"),
                    qa.rules.NotNull("a"),
                    qa.rules.NotNull("name"),
                ],
            ),
            runtime=PolarsRuntime(),
            failing_rows=failures,
        )
        assert [check.status for check in result.checks] == [
            qa.Status.FAILED,
            qa.Status.PASSED,
            qa.Status.FAILED,
        ]
        assert result.checks[2].failing == 1
        # The row whose sum overflows is invalid; the other row still passes.
        overflowed = result.checks[0]
        assert (
            overflowed.applies_to,
            overflowed.passing,
            overflowed.failing,
            overflowed.skipped,
            overflowed.invalid,
            overflowed.invalid_columns,
        ) == (2, 1, 0, 0, 1, ())
        assert overflowed.observed == 0.5
        assert failures.invalid("sum").column("a").to_pylist() == [2**63 - 1]
        assert failures.for_check("sum").num_rows == 0

    def test_a_row_its_where_fails_on_is_invalid_among_those_it_applies_to(
        self,
    ) -> None:
        failures = qa.FailingRows()
        table = {"a": [2**63 - 1, -5, 1], "name": ["x", "y", None]}
        check = qa.rules.NotNull("name", where=(ir.col("a") + 1).gt(0))

        result = qa.run(
            qa.Suite("scoped", dataset=qa.sources.InMemory(table), checks=[check]),
            runtime=PolarsRuntime(),
            failing_rows=failures,
        )

        scoped = result.checks[0]
        assert (
            scoped.applies_to,
            scoped.passing,
            scoped.failing,
            scoped.skipped,
            scoped.invalid,
        ) == (2, 0, 1, 0, 1)
        # Neither the missing name nor the invalid row passed.
        assert scoped.observed == 0.0
        assert failures.invalid(check).column("a").to_pylist() == [2**63 - 1]
        assert failures.all().column("a").to_pylist() == [1]

    def test_a_rule_that_does_not_count_invalid_rows_decides_on_the_valid_ones(
        self,
    ) -> None:
        @dataclasses.dataclass(frozen=True)
        class NoNegativeSums(Rule):
            rule_type: ClassVar[str] = "no_negative_sums"
            revision: ClassVar[int] = 1

            def metrics(self) -> Mapping[str, ir.Agg]:
                total = ir.col("a") + 1
                return {"rows": ir.row_count(), "negative": ir.count_where(total.lt(0))}

            def evaluate(self, values: Mapping[str, Any]) -> Outcome:
                return Outcome.passed_if(
                    values["negative"] == 0, observed=values["rows"]
                )

            def describe(self) -> str:
                return "no sum is negative"

        result = run_on_orders(
            NoNegativeSums(), data=pa.table({"a": [2**63 - 1, 1, 2]})
        )

        [check] = result.checks
        assert (check.status, check.observed, check.applies_to, check.invalid) == (
            Status.PASSED,
            2,
            3,
            1,
        )

    def test_passing_check(self) -> None:
        rule = NotNull("Ward", mostly=0.75)

        check = run_checks(rule).check(rule)

        assert check.status is Status.PASSED
        assert check.check_id == "not_null:Ward"
        assert check.rule_type == "not_null"
        assert check.description == "Ward is present in at least 75% of rows"
        assert check.columns == ("Ward",)
        assert check.severity is Severity.ERROR
        assert (check.observed, check.unit, check.failing) == (
            0.75,
            Unit.SHARE,
            1,
        )
        assert check.required == Requirement(minimum=0.75)
        assert check.message == "1 of 4 rows is missing Ward"
        assert check.error is None

    def test_failing_check(self) -> None:
        check = run_checks(NotNull("Licence No.")).check("not_null:Licence No.")

        assert check.status is Status.FAILED
        assert (check.observed, check.failing) == (0.75, 1)
        assert check.required == Requirement(minimum=1.0)

    def test_violated_warning_is_warned_and_the_run_still_passes(self) -> None:
        result = run_checks(NotNull("Licence No.", severity=Severity.WARN))

        assert result.check("not_null:Licence No.").status is Status.WARNED
        assert result.passed

    def test_missing_column_is_an_error_for_that_check_only(self) -> None:
        result = run_checks(NotNull("Phone"), NotNull("Ward", mostly=0.5))

        assert [c.status for c in result.checks] == [Status.ERROR, Status.PASSED]
        assert result.check("not_null:Phone").error == computing(
            "column 'Phone' not found"
        )

    def test_a_literal_the_runtime_cannot_hold_is_an_error_for_that_check_only(
        self,
    ) -> None:
        beyond = Satisfies(ir.col("Ward").lt(2**130), name="beyond_128_bits")

        result = run_checks(beyond, NotNull("Ward", mostly=0.5))

        assert [c.status for c in result.checks] == [Status.ERROR, Status.PASSED]
        assert result.check(beyond).error == computing(
            "polars cannot represent the literal "
            "1361129467683753853853498429727072845824: "
            "integers must be between -2**127 and 2**127 - 1",
            ErrorType.NOT_SUPPORTED,
            helps="Use a source and runtime that support it.",
        )
        assert result.error is None

    @pytest.mark.parametrize(
        ("rule", "error_type", "cause", "message"),
        [
            (
                Exploding(),
                ErrorType.UNKNOWN,
                "KeyError",
                f"Exploding.evaluate raised KeyError. {LOGGED}",
            ),
            (
                NotAnOutcome(),
                ErrorType.INVALID_DEFINITION,
                None,
                "NotAnOutcome.evaluate returned bool, not an Outcome. "
                f"{FIX_DEFINITION}",
            ),
            (
                Contradicting(),
                ErrorType.UNKNOWN,
                "ValueError",
                f"Contradicting.evaluate raised ValueError. {LOGGED}",
            ),
            (
                Refusing(),
                ErrorType.INVALID_DATA,
                None,
                "the licences have no issue dates. Load the issue dates first.",
            ),
        ],
        ids=["raises", "wrong type", "contradicts its range", "in its own words"],
    )
    def test_misbehaving_rule_is_an_error_for_that_check_only(
        self, rule: Rule, error_type: ErrorType, cause: str | None, message: str
    ) -> None:
        result = run_checks(rule, NotNull("Ward", mostly=0.5))

        assert [c.status for c in result.checks] == [Status.ERROR, Status.PASSED]
        # The rule's own code stopped it, so the rule raised it.
        assert result.check(rule).error == ErrorInfo(
            Step.DECIDE,
            error_type,
            type(rule).__name__,
            f"Could not decide the check: {message}",
            cause=cause,
        )

    def test_a_rules_error_text_is_logged_with_the_check_not_recorded(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="quollara"):
            result = run_checks(Leaking())

        error = result.check("leaking").error
        assert error is not None
        assert "A12-3456" not in json.dumps(result.to_dict())
        [record] = caplog.records
        assert (record.name, record.levelno) == ("quollara.api", logging.WARNING)
        assert record.getMessage() == f"Check 'leaking': {error.message}"
        assert record.exc_info is not None
        logged = record.exc_info[1]
        assert logged is not None
        assert "A12-3456" in str(logged.__cause__)

    def test_quollaras_own_findings_are_whole_in_the_record_and_not_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger="quollara"):
            result = run_checks(NotNull("Phone"), NotAnOutcome())

        assert [c.status for c in result.checks] == [Status.ERROR, Status.ERROR]
        assert caplog.records == []

    def test_a_query_the_engine_rejects_is_that_checks_error_with_its_code(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        dataset = SQLiteDataset(pa.table({"s": ["a", None]}))
        # SQLite has no REGEXP, so it rejects the pattern's query.
        checks = [qa.rules.Matches("s", "a"), NotNull("s")]
        suite = qa.Suite("s", dataset=dataset, checks=checks)

        with caplog.at_level(logging.WARNING, logger="quollara"):
            result = qa.run(suite, runtime=SQLiteRuntime())

        rejected, other = result.checks
        assert other.status is Status.FAILED
        assert rejected.error == ErrorInfo(
            Step.COMPUTE,
            ErrorType.UNKNOWN,
            "SQLiteRuntime",
            "Could not compute the check: sqlite rejected query: no such function: "
            f"REGEXP. {LOGGED}",
            cause="sqlite3.OperationalError",
            engine_code="SQLITE_ERROR",
        )
        [record] = caplog.records
        assert record.getMessage() == f"Check 'matches:s': {rejected.error.message}"

    def test_a_value_its_type_cannot_hold_makes_only_its_row_invalid(self) -> None:
        result = run_checks(
            Between("quantity", 1, 5), dataset=DeclaredColumns("quantity")
        )

        [check] = result.checks
        assert (
            check.applies_to,
            check.passing,
            check.failing,
            check.skipped,
            check.invalid,
            check.invalid_columns,
        ) == (3, 1, 0, 1, 1, ("quantity",))
        assert check.status is Status.FAILED

    def test_each_column_with_invalid_values_is_a_warning_in_data_order(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Declared in another order than the data's.
        dataset = DeclaredColumns("shipped", "quantity", "order_id")

        with caplog.at_level(logging.WARNING, logger="quollara"):
            result = run_checks(NotNull("order_id"), dataset=dataset)

        assert result.warnings == (
            ErrorInfo(
                Step.READ,
                ErrorType.INVALID_DATA,
                "DeclaredColumns",
                "1 of 3 values in quantity is not a valid int64. List it in missing=.",
                details={
                    "column": "quantity",
                    "invalid": 1,
                    "values": 3,
                    "expected": "a valid int64",
                },
            ),
            ErrorInfo(
                Step.READ,
                ErrorType.INVALID_DATA,
                "DeclaredColumns",
                "2 of 3 values in shipped are not a valid date32[day]. List it in "
                "missing=.",
                details={
                    "column": "shipped",
                    "invalid": 2,
                    "values": 3,
                    "expected": "a valid date32[day]",
                },
            ),
        )
        # order_id has no invalid value; a check that reads no invalid value
        # is unaffected, and so is the run.
        assert result.status is Status.PASSED
        assert result.error is None
        # The counts never quote a value, so nothing is logged.
        assert caplog.records == []

    def test_invalid_values_are_not_counted_when_the_checks_cannot_be_computed(
        self,
    ) -> None:
        result = run_checks(
            NotNull("order_id"),
            dataset=DeclaredColumns("quantity"),
            runtime=FailingRuntime(),
        )

        assert result.error is not None
        assert result.error.step is Step.COMPUTE
        assert result.warnings == ()

    def test_invalid_values_come_before_a_later_failure(self) -> None:
        dataset = SQLiteDataset(pa.table({"n": [None, 2], "s": ["a", "b"]}))
        dataset.relation.invalid_values = {
            "s": SqlInvalidValues("(\"s\" = 'b')", InvalidValues("valid text"))
        }
        dataset.release_error = RuntimeError("socket closed")
        suite = qa.Suite("numbers", dataset=dataset, checks=[qa.rules.NotNull("n")])

        with patch.object(
            dataset.relation,
            "fetch",
            autospec=True,
            side_effect=ExecutionError("lost connection"),
        ):
            result = qa.run(
                suite, runtime=SQLiteRuntime(), failing_rows=qa.FailingRows()
            )

        assert result.error is not None
        assert result.error.step is Step.LOAD_FAILING_ROWS
        assert [(w.step, w.details.get("column")) for w in result.warnings] == [
            (Step.READ, "s"),
            (Step.CLEAN_UP, None),
        ]

    def test_a_check_has_the_first_of_its_errors(self) -> None:
        check = run_checks(TwoMissing()).checks[0]

        assert check.error == computing("column 'Phone' not found")

    def test_the_authors_description_is_shown_and_the_rule_kept_as_its_definition(
        self,
    ) -> None:
        described = NotNull("Ward", mostly=0.75, description="each licence has a ward")

        check = run_checks(described, NotNull("Licence No.")).check(described)
        plain = run_checks(NotNull("Licence No.")).check("not_null:Licence No.")

        assert check.description == "each licence has a ward"
        assert check.statement == "Ward is present in at least 75% of rows"
        assert (
            plain.description == plain.statement == "Licence No. has no missing values"
        )

    def test_an_errored_check_keeps_the_authors_description(self) -> None:
        described = NotNull("Phone", description="each licence has a phone")

        check = run_checks(described).check(described)

        assert check.status is Status.ERROR
        assert check.description == "each licence has a phone"
        assert check.statement == "Phone has no missing values"

    def test_a_vacuous_pass_has_no_range(self) -> None:
        empty = InMemory(pa.table({"Ward": pa.array([], pa.int64())}), name="empty")

        check = run_checks(NotNull("Ward"), dataset=empty).check("not_null:Ward")

        assert check.status is Status.PASSED
        assert (check.observed, check.required) == (None, None)
        assert check.message == "no rows to check"

    def test_the_range_and_unit_reach_the_result(self) -> None:
        check = run_checks(MissingWardLimit()).check("missing_ward_limit:Ward")

        assert check.status is Status.PASSED
        assert check.unit is Unit.COUNT
        assert check.observed == 1
        assert check.required == Requirement(maximum=2)

    def test_the_rows_a_check_skipped_reach_the_result(self) -> None:
        check = run_checks(SkipsMissingWards()).check("skips_missing_wards:Ward")

        assert (check.skipped, check.missing_columns) == (1, ("Ward",))

    def test_every_row_a_check_applies_to_is_in_one_count(self) -> None:
        # Licence No. is missing in 1 of 4 rows; Ward is 5, 25, missing, 6.
        result = run_checks(NotNull("Licence No."), qa.rules.InSet("Ward", [5, 6]))

        assert [counts(check) for check in result.checks] == [
            (4, 3, 1, 0),
            (4, 2, 1, 1),
        ]

    def test_a_check_with_where_counts_only_its_rows(self) -> None:
        check = run_checks(
            NotNull("Ward", where=ir.col("Licence No.").is_not_null())
        ).checks[0]

        assert counts(check) == (3, 2, 1, 0)

    def test_a_marker_in_a_where_column_gives_the_check_a_version_of_its_own(
        self,
    ) -> None:
        # From the 0.1.0 acceptance test: a failure became a pass while the
        # check and suite versions stayed the same.
        data = InMemory(
            {
                "fine": [None, 50.0, None, None],
                "phone": ["None", "None", "4165550000", None],
            },
            name="inspections",
        )
        check = Absent("fine", where=ir.col("phone").eq("None"))

        default = run(Suite("s", dataset=data, checks=[check]), runtime=PolarsRuntime())
        marked = run(
            Suite(
                "s",
                dataset=data,
                checks=[check],
                missing=qa.Missing([qa.NAN], phone=["None"]),
            ),
            runtime=PolarsRuntime(),
        )

        before, after = default.checks[0], marked.checks[0]
        # Two rows hold "None", one with a fine; marked missing, none applies.
        assert (before.applies_to, before.failing, before.status) == (
            2,
            1,
            Status.FAILED,
        )
        assert (after.applies_to, after.failing, after.status) == (
            0,
            0,
            Status.PASSED,
        )
        assert before.check_version != after.check_version
        assert default.suite_version != marked.suite_version
        assert before.check_id == after.check_id == "absent:fine"
        assert before.columns == after.columns == ("fine", "phone")

    def test_a_check_of_an_aggregate_applies_to_every_row_read(self) -> None:
        check = run_checks(AtMostRows()).checks[0]

        assert counts(check) == (4, None, None, None)

    def test_with_no_rows_every_count_is_zero(self) -> None:
        empty = InMemory(
            pa.table(
                {
                    "Licence No.": pa.array([], pa.string()),
                    "Ward": pa.array([], pa.int64()),
                }
            ),
            name="licences",
        )

        result = run_checks(
            NotNull("Licence No."), qa.rules.InSet("Ward", [5, 6]), dataset=empty
        )

        assert [counts(check) for check in result.checks] == [(0, 0, 0, 0)] * 2

    def test_a_rule_that_counts_more_rows_than_it_applies_to_is_an_error(
        self,
    ) -> None:
        check = run_checks(OverCounting()).checks[0]

        assert check.status is Status.ERROR
        assert check.error == ErrorInfo(
            Step.DECIDE,
            ErrorType.INVALID_DEFINITION,
            "OverCounting",
            "Could not decide the check: OverCounting counted 5 failing and 3 "
            f"skipped rows, more than the 4 the check applies to. {FIX_DEFINITION}",
        )
        assert counts(check) == (None, None, None, None)

    def test_an_errored_check_skipped_nothing_it_can_report(self) -> None:
        gone = InMemory({"Licence No.": ["B02-4741962"]}, name="no wards")

        check = run_checks(SkipsMissingWards(), dataset=gone).check(
            "skips_missing_wards:Ward"
        )

        assert check.status is Status.ERROR
        assert (check.skipped, check.missing_columns) == (None, ())

    def test_unreadable_dataset_means_no_check_runs(self) -> None:
        dataset = FailingDataset(OSError("disk unavailable"))

        result = run_checks(NotNull("Ward"), NotNull("Licence No."), dataset=dataset)

        assert result.row_count is None
        assert result.source is None
        assert [c.status for c in result.checks] == [Status.NOT_RUN, Status.NOT_RUN]
        assert {c.error for c in result.checks} == {None}
        assert result.error == ErrorInfo(
            Step.READ,
            ErrorType.UNKNOWN,
            "FailingDataset",
            "Could not read dataset 'failing': FailingDataset raised OSError. "
            "The full error is in the 'quollara' log. No check ran.",
            cause="OSError",
        )
        assert result.status is Status.ERROR
        with pytest.raises(ChecksFailedError, match="Could not read dataset"):
            result.raise_for_failures()

    def test_a_dataset_the_runtime_cannot_read_means_no_check_runs(self) -> None:
        result = run_checks(
            NotNull("Ward"), NotNull("Licence No."), dataset=NameOnlyDataset()
        )

        assert [c.status for c in result.checks] == [Status.NOT_RUN, Status.NOT_RUN]
        assert result.error == ErrorInfo(
            Step.READ,
            ErrorType.NOT_SUPPORTED,
            "PolarsRuntime",
            "Could not read dataset 'orders': PolarsRuntime reads a dataset by "
            "taking a snapshot of it, and NameOnlyDataset has no snapshot(). Use "
            "a source and runtime that support it. No check ran.",
        )
        assert (result.row_count, result.source) == (None, None)
        with pytest.raises(ChecksFailedError):
            result.raise_for_failures()

    def test_a_runtime_refuses_a_dataset_before_reading_it(self) -> None:
        dataset = CountingDataset({"Ward": [5, None]})

        result = run_checks(
            NotNull("Ward"), dataset=dataset, runtime=SnapshotRefusing()
        )

        assert result.error is not None
        assert (result.error.step, result.error.type, result.error.raised_by) == (
            Step.READ,
            ErrorType.NOT_SUPPORTED,
            "SnapshotRefusing",
        )
        assert result.error.message == (
            "Could not read dataset 'counted': refusing reads no snapshots. Use a "
            "source and runtime that support it. No check ran."
        )
        assert result.check("not_null:Ward").status is Status.NOT_RUN
        assert dataset.snapshots == 0

    def test_a_source_error_is_reported_with_the_dataset_name(self) -> None:
        dataset = FailingDataset(SourceError("https://example.org/a.csv: HTTP 404"))

        result = run_checks(NotNull("Ward"), dataset=dataset)

        assert result.error is not None
        assert result.error.message == (
            "Could not read dataset 'failing': https://example.org/a.csv: HTTP 404. "
            "No check ran."
        )
        assert (result.error.raised_by, result.error.cause) == ("FailingDataset", None)

    @pytest.mark.parametrize(
        "reason", ["HTTP 404", "HTTP 404.", "HTTP 404\n", "HTTP 404.\n\n"]
    )
    def test_a_reason_ends_its_sentence_once(self, reason: str) -> None:
        dataset = FailingDataset(SourceError(reason))

        result = run_checks(NotNull("Ward"), dataset=dataset)

        assert result.error is not None
        assert result.error.message == (
            "Could not read dataset 'failing': HTTP 404. No check ran."
        )

    def test_a_sql_source_that_fails_as_it_opens_is_a_read_error(self) -> None:
        class BrokenSql:
            name = "orders"
            dialect = "sqlite"

            @contextmanager
            def open_sql(self, where: object = None) -> Iterator[Any]:
                raise KeyError("token")
                yield

        result = run_checks(
            NotNull("Ward"), dataset=BrokenSql(), runtime=SQLiteRuntime()
        )

        assert result.error == ErrorInfo(
            Step.READ,
            ErrorType.UNKNOWN,
            "BrokenSql",
            "Could not read dataset 'orders': BrokenSql raised KeyError. The full "
            "error is in the 'quollara' log. No check ran.",
            cause="KeyError",
        )
        assert [c.status for c in result.checks] == [Status.NOT_RUN]

    def test_the_result_records_the_snapshot_that_was_checked(self) -> None:
        result = run_checks(NotNull("Ward"))

        snapshot = result.source
        assert snapshot is not None
        assert snapshot.name == "in-memory dict"
        assert snapshot.taken_at is not None
        assert result.started_at <= snapshot.taken_at <= result.finished_at

    def test_a_run_takes_exactly_one_snapshot(self) -> None:
        dataset = CountingDataset({"Ward": [5, None]})

        run_checks(NotNull("Ward"), NotNull("Ward", name="ward_again"), dataset=dataset)

        assert dataset.snapshots == 1

    def test_the_snapshot_is_recorded_even_when_the_runtime_fails(self) -> None:
        result = run_checks(NotNull("Ward"), runtime=FailingRuntime())

        assert result.source is not None
        assert result.source.name == "in-memory dict"

    def test_runtime_failure_means_no_check_runs(self) -> None:
        result = run_checks(NotNull("Ward"), runtime=FailingRuntime())

        assert result.check("not_null:Ward").status is Status.NOT_RUN
        assert result.error == ErrorInfo(
            Step.COMPUTE,
            ErrorType.UNKNOWN,
            "FailingRuntime",
            "Could not compute the checks: out of memory. No check ran.",
        )
        assert result.runtime == "failing"

    @pytest.mark.parametrize("stage", ["source", "runtime"])
    def test_execution_failure_is_recorded_even_when_no_checks_are_defined(
        self,
        stage: str,
    ) -> None:
        result = run_checks(
            dataset=FailingDataset(SourceError("unavailable"))
            if stage == "source"
            else LICENCES,
            runtime=FailingRuntime() if stage == "runtime" else None,
        )

        assert result.checks == ()
        assert result.status is Status.ERROR
        assert not result.passed
        assert result.error is not None
        assert result.error.step is (Step.READ if stage == "source" else Step.COMPUTE)
        said = "read dataset" if stage == "source" else "compute the checks"
        with pytest.raises(ChecksFailedError, match=f"Could not {said}"):
            result.raise_for_failures()

    def test_the_runtime_is_handed_only_well_typed_keys(self) -> None:
        runtime = RecordingRuntime()
        checks = (
            NotNull("Ward", mostly=0.5),
            Between("Licence No.", 1, 5),
            NotNull("Phone"),
        )

        result = run_checks(*checks, runtime=runtime)

        schema = LICENCES.snapshot().table.schema
        handed = runtime.plans[0].metrics
        for metric in handed.values():
            typecheck.check(metric, schema)  # raises for an ill-typed key
        assert len(handed) < sum(len(check.metrics()) for check in checks)
        assert [c.status for c in result.checks] == [
            Status.PASSED,
            Status.ERROR,
            Status.ERROR,
        ]

    @pytest.mark.parametrize(
        ("check", "error"),
        [
            (
                Between("status", 1, 5, where=ir.col("missing").eq("x")),
                computing("where=: column 'missing' not found"),
            ),
            (
                Between("status", 1, 5),
                computing(
                    "between cannot compare col('status') (string) with 1 (integer)",
                    ErrorType.INVALID_DEFINITION,
                    helps=FIX_DEFINITION,
                ),
            ),
            (
                Between("quantity", 1, 5, where=ir.col("quantity")),
                computing(
                    "where= expects a boolean, but col('quantity') is int64",
                    ErrorType.INVALID_DEFINITION,
                    helps=FIX_DEFINITION,
                ),
            ),
        ],
        ids=["broken_where_wins_over_own_error", "own_error", "where_not_boolean"],
    )
    def test_type_errors_are_typed_and_read_as_the_type_checker_says(
        self, check: Rule, error: ErrorInfo
    ) -> None:
        result = run_checks(check, NotNull("quantity"), dataset=ORDERS)

        assert result.checks[0].error == error
        assert result.checks[1].status is Status.PASSED

    def test_the_whole_suite_is_computed_in_one_call(self) -> None:
        runtime = RecordingRuntime()

        result = run_checks(NotNull("Ward"), NotNull("Licence No."), runtime=runtime)

        assert len(runtime.plans) == 1
        assert len(runtime.plans[0].metrics) == 4
        assert result.runtime == "recording"

    def test_records_where_and_when_it_ran(self, mock_clock: MagicMock) -> None:
        result = run_checks(NotNull("Ward", mostly=0.5))

        assert uuid.UUID(result.run_id)
        assert result.suite == "business_licences"
        assert result.dataset == "licences"
        assert result.runtime == "polars"
        assert result.quollara_version == version
        assert (result.started_at, result.finished_at) == (STARTED, FINISHED)
        assert result.row_count == 4
        assert mock_clock.call_count == 2

    def test_each_run_has_a_new_id(self) -> None:
        first, second = run_checks(NotNull("Ward")), run_checks(NotNull("Ward"))

        assert first.run_id != second.run_id

    def test_counts_stay_in_the_result_and_rows_stay_in_the_view(self) -> None:
        failures = qa.FailingRows()

        result = run_capturing(qa.rules.NotNull("Business Phone"), failures=failures)

        check = result.check("not_null:Business Phone")
        assert check.failing == 3
        assert failures.run_id == result.run_id
        assert failures.for_check(check.check_id).column(
            "Business Phone"
        ).to_pylist() == [
            None,
            None,
            None,
        ]

    def test_captured_rows_respect_the_limit(self) -> None:
        failures = qa.FailingRows(limit=2)

        result = run_capturing(qa.rules.NotNull("Business Phone"), failures=failures)

        assert result.check("not_null:Business Phone").failing == 3
        assert failures.for_check("not_null:Business Phone").num_rows == 2
        assert failures.for_check("not_null:Business Phone").column(
            "Ward"
        ).to_pylist() == [
            25,
            None,
        ]

    def test_passing_check_captures_the_rows_it_tolerated(self) -> None:
        failures = qa.FailingRows()
        rule = qa.rules.NotNull("Licence No.", mostly=0.5)

        result = run_capturing(rule, failures=failures)

        assert result.check(rule).status is qa.Status.PASSED
        assert failures.for_check(rule).num_rows == 2

    def test_all_combines_checks_with_reasons_in_suite_order(self) -> None:
        failures = qa.FailingRows()

        run_capturing(
            qa.rules.NotNull("Licence No."), qa.rules.NotNull("Ward"), failures=failures
        )

        assert [row["failed_checks"] for row in failures.all().to_pylist()] == [
            ["not_null:Licence No."],
            ["not_null:Ward"],
            ["not_null:Licence No."],
        ]

    def test_failing_rows_of_a_dataset_without_columns_keep_their_count(
        self,
    ) -> None:
        failures = qa.FailingRows()
        table = pa.table({"Ward": [5, 25]}).drop_columns(["Ward"])
        never = Satisfies(ir.lit(False), name="never")

        result = qa.run(
            qa.Suite("s", dataset=InMemory(table), checks=[never]),
            runtime=PolarsRuntime(),
            failing_rows=failures,
        )

        assert result.check(never).failing == 2
        assert failures.for_check(never).num_rows == 2
        assert failures.all().column("failed_checks").to_pylist() == [
            ["never"],
            ["never"],
        ]

    def test_rows_can_be_found_by_name(self) -> None:
        failures = qa.FailingRows()

        run_capturing(qa.rules.NotNull("Ward", name="ward_present"), failures=failures)

        assert failures.for_check("ward_present").num_rows == 1

    def test_missing_column_captures_nothing_for_that_check(self) -> None:
        failures = qa.FailingRows()

        result = run_capturing(
            qa.rules.NotNull("Phone"), qa.rules.NotNull("Ward"), failures=failures
        )

        phone = result.check("not_null:Phone")
        assert phone.status is qa.Status.ERROR
        assert phone.error == computing("column 'Phone' not found")
        assert failures.check_ids == ("not_null:Ward",)

    def test_a_failing_row_condition_that_cannot_run_makes_the_check_an_error(
        self,
    ) -> None:
        failures = qa.FailingRows()

        result = run_capturing(IllTypedCondition(), failures=failures)

        check = result.check("ill_typed_condition")
        assert check.status is qa.Status.ERROR
        assert check.error == ErrorInfo(
            Step.COMPUTE,
            ErrorType.INVALID_DEFINITION,
            "PolarsRuntime",
            "Could not find the check's failing rows: failing_rows expects a "
            f"boolean, but col('Ward') is int64. {FIX_DEFINITION}",
        )

    def test_a_rerun_replaces_the_held_rows(self) -> None:
        failures = qa.FailingRows()
        run_capturing(qa.rules.NotNull("Ward"), failures=failures)

        second = run_capturing(qa.rules.NotNull("Licence No."), failures=failures)

        assert failures.run_id == second.run_id
        assert failures.check_ids == ("not_null:Licence No.",)

    def test_without_a_view_no_rows_are_captured(self) -> None:
        runtime = RecordingRuntime()
        suite = qa.Suite(
            "s", dataset=LICENCES_WITH_PHONES, checks=[qa.rules.NotNull("Ward")]
        )

        result = qa.run(suite, runtime=runtime)

        assert dict(runtime.plans[0].failing_rows) == {}
        assert result.check("not_null:Ward").failing == 1

    @pytest.mark.parametrize(
        "dataset",
        [UnavailableDataset(), NameOnlyDataset()],
        ids=["source fails", "runtime cannot read"],
    )
    def test_a_run_that_read_nothing_leaves_the_saved_rows_alone(
        self, dataset: Dataset
    ) -> None:
        failures = qa.FailingRows()
        first = run_capturing(qa.rules.NotNull("Ward"), failures=failures)

        result = run_capturing(
            qa.rules.NotNull("Ward"), failures=failures, dataset=dataset
        )

        assert result.error is not None
        assert result.error.step is Step.READ
        assert result.check("not_null:Ward").status is qa.Status.NOT_RUN
        assert failures.run_id == first.run_id
        assert failures.for_check("not_null:Ward").column("Ward").to_pylist() == [None]

    def test_rows_stay_out_of_the_serialized_result(self) -> None:
        failures = qa.FailingRows()
        data = run_capturing(qa.rules.NotNull("Ward"), failures=failures).to_dict()

        assert "failing_rows" not in data
        assert "exported_rows" not in data["checks"][0]
        assert failures.for_check("not_null:Ward").num_rows == 1

    @pytest.mark.parametrize(
        "rule",
        [
            qa.rules.NotNull("amount"),
            qa.rules.Between("amount", low=0.01),
            qa.rules.InSet("sku", ["A", "B"]),
            qa.rules.Matches("sku", "^[AB]$"),
            qa.rules.Unique("sku"),
            qa.rules.Satisfies(ir.col("amount").gt(0)),
        ],
        ids=lambda rule: rule.check_id,
    )
    def test_a_check_with_where_is_the_same_check_on_the_rows_it_selects(
        self,
        rule: Rule,
    ) -> None:
        scoped = run_on_orders(dataclasses.replace(rule, where=PAID)).checks[0]
        on_subset = run_on_orders(rule, data=PAID_ORDERS).checks[0]

        def outcome(check: qa.CheckResult) -> tuple[object, ...]:
            return (
                check.status,
                check.observed,
                check.required,
                check.failing,
                check.skipped,
                check.missing_columns,
                check.message,
            )

        assert outcome(scoped) == outcome(on_subset)
        assert scoped.applies_to == PAID_ORDERS.num_rows == 4

    def test_duplicates_are_counted_among_the_rows_in_scope(self) -> None:
        # Across all orders A and B repeat; among new orders nothing does.
        check = run_on_orders(
            qa.rules.Unique("sku", where=ir.col("status").eq("new"))
        ).checks[0]

        assert check.status is qa.Status.PASSED
        assert (check.failing, check.skipped, check.applies_to) == (0, 1, 2)

    def test_failing_rows_are_the_rows_in_scope_that_fail(self) -> None:
        failures = qa.FailingRows()
        rule = qa.rules.NotNull("amount", where=PAID)
        suite = qa.Suite(
            "orders", dataset=qa.sources.InMemory(ORDER_TABLE), checks=[rule]
        )

        qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)

        assert failures.for_check(rule).column("order_id").to_pylist() == [2]

    def test_an_empty_scope_has_nothing_to_check(self) -> None:
        lost = ir.col("status").eq("lost")
        check = run_on_orders(qa.rules.NotNull("amount", where=lost)).checks[0]

        assert check.status is qa.Status.PASSED
        assert (check.applies_to, check.message) == (0, "no rows to check")

    @pytest.mark.parametrize(
        ("where", "error"),
        [
            (
                ir.col("amount"),
                computing(
                    "where= expects a boolean, but col('amount') is double",
                    ErrorType.INVALID_DEFINITION,
                    helps=FIX_DEFINITION,
                ),
            ),
            (ir.col("state").eq("paid"), computing("where=: column 'state' not found")),
        ],
        ids=["not-boolean", "missing-column"],
    )
    def test_a_filter_that_cannot_be_computed_is_an_error_that_names_where(
        self, where: ir.Expr, error: ErrorInfo
    ) -> None:
        result = run_on_orders(
            qa.rules.NotNull("amount", where=where), qa.rules.NotNull("order_id")
        )

        scoped, other = result.checks
        assert (scoped.status, scoped.error, scoped.applies_to) == (
            qa.Status.ERROR,
            error,
            None,
        )
        assert other.status is qa.Status.PASSED

    @pytest.mark.parametrize(
        ("check", "reason"),
        [
            (
                qa.rules.Satisfies(ir.col("status").add(1).gt(0)),
                "add expects a number, but col('status') is string",
            ),
            (
                qa.rules.Satisfies(ir.col("amount").parse(pa.int64()).gt(0)),
                "parse expects a string, but col('amount') is double",
            ),
            (
                qa.rules.NotNull("amount", where=ir.col("status").add(1).gt(0)),
                "where=: add expects a number, but col('status') is string",
            ),
        ],
        ids=["own-add", "own-parse", "where-add"],
    )
    def test_an_expression_that_can_fail_names_where_only_for_where(
        self, check: Rule, reason: str
    ) -> None:
        # A check whose expressions can fail is also limited to the rows they
        # do not fail on; a type error in them is still the check's own.
        error = run_on_orders(check).checks[0].error

        assert error == computing(
            reason, ErrorType.INVALID_DEFINITION, helps=FIX_DEFINITION
        )

    def test_a_check_on_a_declared_column_names_where_only_for_where(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.csv"
        path.write_text("quantity,status\n1,paid\nx,lost\n", encoding="utf-8")
        orders = qa.sources.File(
            path, format=qa.formats.Csv(schema={"quantity": pa.int64()})
        )
        paid = ir.col("status").eq("paid")

        result = qa.run(
            qa.Suite(
                "orders",
                dataset=orders,
                checks=[
                    qa.rules.Matches("quantity", "^1"),
                    qa.rules.NotNull("status", where=ir.col("quantity").matches("^1")),
                    qa.rules.NotNull("quantity", where=paid),
                ],
            ),
            runtime=PolarsRuntime(),
        )

        own, scoped, fine = result.checks
        reason = "matches expects a string, but col('quantity') is int64"
        assert own.error == computing(
            reason, ErrorType.INVALID_DEFINITION, helps=FIX_DEFINITION
        )
        assert scoped.error == computing(
            f"where=: {reason}", ErrorType.INVALID_DEFINITION, helps=FIX_DEFINITION
        )
        assert fine.status is qa.Status.PASSED

    def test_the_generated_sentence_says_where_and_the_authors_words_stay(self) -> None:
        plain = qa.rules.Between("amount", low=0.01, where=PAID)
        described = qa.rules.Between(
            "amount",
            low=0.01,
            where=PAID,
            name="described",
            description="a paid order costs something",
        )

        first, second = run_on_orders(plain, described).checks

        expected = (
            "For rows where status is 'paid', amount is at least 0.01. "
            "Rows missing amount are skipped."
        )
        assert first.description == expected
        assert second.description == "a paid order costs something"
        assert second.statement == expected

    def test_the_filter_keeps_the_check_id_and_adds_its_columns_last(self) -> None:
        check = run_on_orders(qa.rules.NotNull("amount", where=PAID)).checks[0]

        assert check.check_id == "not_null:amount"
        assert check.columns == ("amount", "status")

    def test_a_custom_rule_takes_where_too(self) -> None:
        whole = run_on_orders(AmountsAboveZero()).checks[0]
        new = run_on_orders(AmountsAboveZero(where=ir.col("status").eq("new"))).checks[
            0
        ]

        assert (whole.failing, new.failing) == (1, 0)
        assert new.applies_to == 2

    @pytest.mark.parametrize(
        "rule",
        [
            qa.rules.NotNull("amount"),
            qa.rules.Unique("sku"),
            qa.rules.NotNull("amount", where=ir.col("sku").eq("A")),
        ],
        ids=lambda rule: rule.check_id,
    )
    def test_a_suite_where_runs_every_check_as_if_the_data_held_only_its_rows(
        self, rule: Rule
    ) -> None:
        dataset = qa.sources.InMemory(ORDER_TABLE, name="orders")
        suite = qa.Suite("orders", dataset=dataset, where=PAID, checks=[rule])

        selected = qa.run(suite, runtime=PolarsRuntime())
        on_subset = run_on_orders(rule, data=PAID_ORDERS)

        assert selected.row_count == on_subset.row_count == 4
        assert [c.to_dict() for c in selected.checks] == [
            c.to_dict() for c in on_subset.checks
        ]

    def test_the_part_checked_is_the_same_values_on_every_runtime(self) -> None:
        where = ir.col("sku").eq("A") & ir.lit("paid").eq(ir.col("status"))
        rule = qa.rules.NotNull("amount")
        on_polars = qa.run(
            qa.Suite(
                "orders",
                dataset=qa.sources.InMemory(ORDER_TABLE, name="orders"),
                where=where,
                checks=[rule],
            ),
            runtime=PolarsRuntime(),
        )
        on_sql = qa.run(
            qa.Suite(
                "orders", dataset=SQLiteDataset(ORDER_TABLE), where=where, checks=[rule]
            ),
            runtime=SQLiteRuntime(),
        )

        assert on_polars.row_count == on_sql.row_count == 2
        for result in (on_polars, on_sql):
            assert result.slice == {"sku": "A", "status": "paid"}
            assert result.where == "sku is 'A' and status is 'paid'"
            run = result.to_dict()["run"]
            assert run["slice"] == {"sku": "A", "status": "paid"}
            assert run["slice_types"] == {"sku": "string", "status": "string"}

    def test_a_run_that_reads_nothing_keeps_the_part_it_was_to_check(self) -> None:
        suite = qa.Suite(
            "orders",
            dataset=FailingDataset(OSError()),
            where=ir.col("day").eq(date(2025, 5, 8)),
            checks=[qa.rules.NotNull("amount")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.status is qa.Status.ERROR
        assert result.row_count is None
        assert result.slice == {"day": date(2025, 5, 8)}

    @pytest.mark.parametrize(
        ("where", "selected"),
        [(None, {}), (ir.col("amount").gt(0), None)],
        ids=["every row", "a bound"],
    )
    def test_a_run_of_every_row_or_of_a_bound_has_no_values(
        self, where: ir.Expr | None, selected: dict[str, Any] | None
    ) -> None:
        suite = qa.Suite(
            "orders",
            dataset=qa.sources.InMemory(ORDER_TABLE, name="orders"),
            where=where,
            checks=[qa.rules.NotNull("amount")],
        )

        assert qa.run(suite, runtime=PolarsRuntime()).slice == selected

    def test_failing_rows_come_from_the_rows_a_suite_where_selects(self) -> None:
        failures = qa.FailingRows()
        rule = qa.rules.NotNull("amount")
        dataset = qa.sources.InMemory(ORDER_TABLE, name="orders")
        suite = qa.Suite("orders", dataset=dataset, where=PAID, checks=[rule])

        qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)

        assert failures.for_check(rule).column("order_id").to_pylist() == [2]

    def test_the_result_and_its_reports_say_which_rows_were_checked(self) -> None:
        dataset = qa.sources.InMemory(ORDER_TABLE, name="orders")
        rule = qa.rules.NotNull("amount")
        suite = qa.Suite("orders", dataset=dataset, where=PAID, checks=[rule])

        result = qa.run(suite, runtime=PolarsRuntime())
        every_row = run_on_orders(rule)

        assert (result.where, every_row.where) == ("status is 'paid'", None)
        assert result.to_dict()["run"]["where"] == "status is 'paid'"
        data = section(qa.report.to_text(result, width=2000), "Data")
        assert list(data)[:2] == ["Dataset", "Rows"]
        assert data["Rows"] == "where status is 'paid'"
        assert "Rows" not in section(qa.report.to_text(every_row), "Data")

    @pytest.mark.parametrize(
        ("where", "error_type", "reason"),
        [
            (
                ir.col("state").eq("paid"),
                ErrorType.NOT_FOUND,
                f"where=: column 'state' not found. {NOT_FOUND}",
            ),
            (
                ir.col("amount"),
                ErrorType.INVALID_DEFINITION,
                "where= expects a boolean, but col('amount') is double. "
                f"{FIX_DEFINITION}",
            ),
        ],
        ids=["missing-column", "not-boolean"],
    )
    def test_a_suite_where_that_does_not_fit_the_data_is_a_read_error(
        self, where: ir.Expr, error_type: ErrorType, reason: str
    ) -> None:
        dataset = qa.sources.InMemory(ORDER_TABLE, name="orders")
        rule = qa.rules.NotNull("amount")
        suite = qa.Suite("orders", dataset=dataset, where=where, checks=[rule])

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.error is not None
        assert result.error.message == (
            f"Could not read dataset 'orders': {reason} No check ran."
        )
        assert (result.error.step, result.error.type, result.error.raised_by) == (
            Step.READ,
            error_type,
            "PolarsRuntime",
        )
        assert result.status is qa.Status.ERROR
        assert [c.status for c in result.checks] == [qa.Status.NOT_RUN]
        assert result.row_count is None

    def test_labels_are_recorded_with_the_run(self) -> None:
        suite = qa.Suite("orders", dataset=ORDERS, checks=[NotNull("quantity")])

        result = qa.run(
            suite,
            runtime=PolarsRuntime(),
            labels={"pipeline": "daily_orders", "commit": "a1b2"},
        )

        assert result.labels == {"commit": "a1b2", "pipeline": "daily_orders"}
        assert result.to_dict()["run"]["labels"] == {
            "commit": "a1b2",
            "pipeline": "daily_orders",
        }
        assert qa.run(suite, runtime=PolarsRuntime()).labels == {}

    def test_labels_are_kept_when_the_read_fails(self) -> None:
        suite = qa.Suite(
            "orders",
            dataset=FailingDataset(FileNotFoundError("gone")),
            checks=[NotNull("quantity")],
        )

        result = qa.run(
            suite, runtime=PolarsRuntime(), labels={"pipeline": "daily_orders"}
        )

        assert result.status is Status.ERROR
        assert result.labels == {"pipeline": "daily_orders"}

    @pytest.mark.parametrize(
        ("labels", "error"),
        [({"pipeline": 7}, TypeError), ({"": "x"}, ValueError), ("x", TypeError)],
        ids=["value not text", "empty name", "not a mapping"],
    )
    def test_bad_labels_are_refused_before_anything_is_read(
        self, labels: Any, error: type[Exception]
    ) -> None:
        dataset = CountingDataset({"quantity": [1, 2]})
        suite = qa.Suite("orders", dataset=dataset, checks=[NotNull("quantity")])

        with pytest.raises(error, match="labels"):
            qa.run(suite, runtime=PolarsRuntime(), labels=labels)
        assert dataset.snapshots == 0

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            (
                {"runtime": 5},
                "runtime must be a runtime, such as PolarsRuntime(), got int",
            ),
            (
                {"runtime": PolarsRuntime},
                "runtime must be a runtime, such as PolarsRuntime(), "
                "got the class PolarsRuntime",
            ),
            (
                {"runtime": PolarsRuntime(), "failing_rows": 5},
                "failing_rows must be a qa.FailingRows, got int",
            ),
        ],
        ids=["runtime not a runtime", "runtime class", "failing rows not a view"],
    )
    def test_arguments_of_the_wrong_kind_are_refused_before_anything_is_read(
        self, arguments: dict[str, Any], message: str
    ) -> None:
        dataset = CountingDataset({"quantity": [1, 2]})
        suite = qa.Suite("orders", dataset=dataset, checks=[NotNull("quantity")])

        with pytest.raises(TypeError) as raised:
            qa.run(suite, **arguments)

        assert str(raised.value) == message
        assert dataset.snapshots == 0

    def test_a_suite_of_the_wrong_kind_is_refused(self) -> None:
        with pytest.raises(TypeError) as raised:
            qa.run("orders", runtime=PolarsRuntime())  # type: ignore[arg-type]

        assert str(raised.value) == "suite must be a qa.Suite, got str"

    def test_a_run_must_name_its_runtime(self) -> None:
        dataset = CountingDataset({"quantity": [1, 2]})
        suite = qa.Suite("orders", dataset=dataset, checks=[NotNull("quantity")])

        with pytest.raises(TypeError, match="runtime"):
            qa.run(suite)  # type: ignore[call-arg]
        assert dataset.snapshots == 0

    def test_a_json_column_is_checked_for_missing_values_and_never_compared(
        self,
    ) -> None:
        events = pa.table({"payload": pa.array(['{"a": 1}', None, "null"], pa.json_())})
        suite = qa.Suite(
            "events",
            dataset=qa.sources.InMemory(events, name="events"),
            checks=[NotNull("payload"), qa.rules.Unique("payload")],
            delivery=qa.Delivery(
                availability=qa.delivery.Table(),
                expected_schema=qa.Schema([("payload", pa.json_())]),
            ),
        )
        failures = qa.FailingRows()

        result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)

        assert result.delivery is not None
        assert result.delivery.status is Status.PASSED
        missing, unique = result.checks
        # A JSON null is a value; only the row with no value is missing.
        assert (missing.status, missing.failing) == (Status.FAILED, 1)
        assert failures.for_check(missing).column("payload").to_pylist() == [None]
        assert failures.for_check(missing).schema.field("payload").type == pa.json_()
        assert unique.status is Status.ERROR
        assert unique.error is not None
        assert unique.error.message == (
            "Could not compute the check: payload is json, and Quollara does not "
            "yet compare JSON values. To check a field inside it, select the "
            "field as a column in a view, and check the view."
        )
        assert result.source is not None
        assert [(c.column_name, c.data_type) for c in result.source.columns] == [
            ("payload", "json")
        ]

    def test_a_runtime_without_engine_ids_records_no_engine_jobs(self) -> None:
        suite = qa.Suite("orders", dataset=ORDERS, checks=[NotNull("quantity")])

        result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=qa.FailingRows())

        assert result.engine_jobs == ()
        assert result.to_dict()["engine_jobs"] == []

    def test_engine_work_is_recorded_under_the_step_it_was_sent_for(self) -> None:
        suite = qa.Suite("orders", dataset=ORDERS, checks=[NotNull("quantity")])

        result = qa.run(suite, runtime=SendingRuntime(), failing_rows=qa.FailingRows())

        assert result.status is Status.PASSED
        assert [(job.step, job.job_id) for job in result.engine_jobs] == [
            (Step.READ, "metadata"),
            (Step.COMPUTE, "checks"),
            (Step.LOAD_FAILING_ROWS, "failing rows"),
            (Step.CLEAN_UP, "drop"),
        ]
        assert [row["position"] for row in result.to_dict()["engine_jobs"]] == [
            0,
            1,
            2,
            3,
        ]

    def test_the_work_of_a_failed_read_is_kept(self) -> None:
        suite = qa.Suite("orders", dataset=ORDERS, checks=[NotNull("quantity")])

        result = qa.run(suite, runtime=SendingRuntime(fail="read"))

        assert result.error is not None
        assert result.error.step is Step.READ
        assert [(job.step, job.job_id) for job in result.engine_jobs] == [
            (Step.READ, "metadata"),
            (Step.READ, "drop"),
        ]

    def test_work_sent_while_leaving_after_a_failure_is_clean_up(self) -> None:
        suite = qa.Suite("orders", dataset=ORDERS, checks=[NotNull("quantity")])

        result = qa.run(suite, runtime=SendingRuntime(fail="compute"))

        assert result.error is not None
        assert result.error.step is Step.COMPUTE
        assert [(job.step, job.job_id) for job in result.engine_jobs] == [
            (Step.READ, "metadata"),
            (Step.COMPUTE, "checks"),
            (Step.CLEAN_UP, "drop"),
        ]

    def test_each_run_records_only_its_own_work(self) -> None:
        suite = qa.Suite("orders", dataset=ORDERS, checks=[NotNull("quantity")])

        first = qa.run(suite, runtime=SendingRuntime())
        second = qa.run(suite, runtime=SendingRuntime())

        assert len(first.engine_jobs) == len(second.engine_jobs) == 3
        assert engine_jobs.run_id() is None

    # A delivery is decided before any check: there, readable, as expected,
    # enough rows. A finding about it fails the run; failing to look errors.

    def test_a_delivery_not_there_fails_the_run_and_no_check_runs(
        self, tmp_path: Path
    ) -> None:
        missing = tmp_path / "prices_20261112.csv"
        suite = qa.Suite(
            "prices",
            dataset=qa.sources.File(missing),
            delivery=qa.Delivery(availability=qa.delivery.File()),
            checks=[NotNull("price")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.status is Status.FAILED
        assert result.error is None
        assert result.delivery is not None
        assert result.delivery.availability.message == f"no file {missing}"
        # Looked at, never read: where it looked, and nothing found.
        assert result.source is not None
        assert (result.source.read, result.source.files) == (False, ())
        assert [(c.status, c.message) for c in result.checks] == [
            (Status.NOT_RUN, "the delivery is not there")
        ]
        assert record.read(result.to_dict()) == result

    def test_a_delivery_that_cannot_be_read_is_a_finding_about_it(
        self, tmp_path: Path
    ) -> None:
        short = tmp_path / "positions.csv"
        short.write_text("account,quantity\nA1,5\nA2\n")
        dataset = qa.sources.File(short)
        checks = [NotNull("account")]

        delivered = qa.run(
            qa.Suite(
                "positions",
                dataset=dataset,
                delivery=qa.Delivery(availability=qa.delivery.File()),
                checks=checks,
            ),
            runtime=PolarsRuntime(),
        )
        undeclared = qa.run(
            qa.Suite("positions", dataset=dataset, checks=checks),
            runtime=PolarsRuntime(),
        )

        assert delivered.status is Status.FAILED
        assert delivered.delivery is not None
        assert delivered.delivery.availability.status is Status.PASSED
        assert delivered.source is not None
        assert not delivered.source.read
        assert delivered.source.files[0].size == short.stat().st_size
        assert delivered.source.files[0].sha256 is None
        assert delivered.delivery.readable.message == (
            "could not read the CSV: 1 row does not have the header's 2 fields: "
            "row 3 has 1 (the header is row 1)"
        )
        assert undeclared.status is Status.ERROR
        assert undeclared.error is not None
        assert undeclared.error.type is ErrorType.INVALID_DATA

    @pytest.mark.parametrize(
        ("min_rows", "status"), [(1, Status.FAILED), (0, Status.PASSED)]
    )
    def test_an_empty_delivery_fails_unless_its_rows_allow_none(
        self, tmp_path: Path, min_rows: int, status: Status
    ) -> None:
        header_only = tmp_path / "positions.csv"
        header_only.write_text("account,quantity\n")
        suite = qa.Suite(
            "positions",
            dataset=qa.sources.File(header_only),
            delivery=qa.Delivery(availability=qa.delivery.File(), min_rows=min_rows),
            checks=[NotNull("account")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.status is status
        assert result.delivery is not None
        least = "1 row" if min_rows == 1 else f"{min_rows} rows"
        held = f"holds 0 rows; at least {least} expected"
        assert result.delivery.rows.message == held
        assert result.row_count == 0

    def test_the_expected_schema_checks_and_never_changes_how_columns_are_read(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "positions.csv"
        path.write_text("account,quantity\nA1,5\nA2,250\n")
        expected = qa.Schema([("account", pa.string()), ("quantity", pa.int64())])

        def suite(dataset: qa.sources.File) -> qa.Suite:
            return qa.Suite(
                "positions",
                dataset=dataset,
                delivery=qa.Delivery(
                    availability=qa.delivery.File(), expected_schema=expected
                ),
                checks=[Between("quantity", 1, 100)],
            )

        as_text = qa.run(suite(qa.sources.File(path)), runtime=PolarsRuntime())
        typed = qa.run(
            suite(
                qa.sources.File(
                    path, format=qa.formats.Csv(schema={"quantity": pa.int64()})
                )
            ),
            runtime=PolarsRuntime(),
        )

        assert as_text.delivery is not None
        assert as_text.delivery.expected_schema is not None
        assert [m.message for m in as_text.delivery.schema_mismatches] == [
            "quantity is string, not int64"
        ]
        assert as_text.checks[0].status is Status.NOT_RUN
        assert typed.delivery is not None
        assert typed.delivery.status is Status.PASSED
        assert typed.checks[0].failing == 1
        assert typed.source is not None
        assert [c.data_type for c in typed.source.columns] == ["string", "int64"]

    def test_a_column_its_format_types_but_the_file_lacks_is_not_as_expected(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "positions.csv"
        path.write_text("account,qty\nA1,5\n")
        dataset = qa.sources.File(
            path, format=qa.formats.Csv(schema={"quantity": pa.int64()})
        )
        expected = qa.Schema([("account", pa.string()), ("quantity", pa.int64())])
        suite = qa.Suite(
            "positions",
            dataset=dataset,
            delivery=qa.Delivery(
                availability=qa.delivery.File(), expected_schema=expected
            ),
            checks=[NotNull("account")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        # The file is read; the agreement says what it lacks.
        assert result.status is Status.FAILED
        assert result.delivery is not None
        assert result.delivery.readable.status is Status.PASSED
        schema = result.delivery.expected_schema
        assert schema is not None
        assert schema.reason == "columns_mismatch"
        assert "missing column quantity" in [
            m.message for m in result.delivery.schema_mismatches
        ]

    def test_without_an_agreement_only_checks_on_the_lacking_column_error(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "positions.csv"
        path.write_text("account,qty\nA1,5\n")
        dataset = qa.sources.File(
            path, format=qa.formats.Csv(schema={"quantity": pa.int64()})
        )
        suite = qa.Suite(
            "positions",
            dataset=dataset,
            delivery=qa.Delivery(availability=qa.delivery.File()),
            checks=[NotNull("account"), NotNull("quantity")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.delivery is not None
        assert result.delivery.status is Status.PASSED
        assert result.check("not_null:account").status is Status.PASSED
        missing = result.check("not_null:quantity")
        assert missing.status is Status.ERROR
        assert missing.error is not None
        assert missing.error.type is ErrorType.NOT_FOUND

    def test_values_that_do_not_read_as_the_expected_type_fail_the_schema(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "positions.csv"
        path.write_text('account,quantity\nA1,"1,234"\nA2,5\n')
        expected = qa.Schema([("account", pa.string()), ("quantity", pa.int64())])
        suite = qa.Suite(
            "positions",
            dataset=qa.sources.File(
                path, format=qa.formats.Csv(schema={"quantity": pa.int64()})
            ),
            delivery=qa.Delivery(
                availability=qa.delivery.File(), expected_schema=expected
            ),
            checks=[NotNull("account")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.delivery is not None
        assert result.delivery.expected_schema is not None
        assert [m.message for m in result.delivery.schema_mismatches] == [
            "quantity: 1 of 2 values is not a valid int64"
        ]
        assert result.checks[0].status is Status.NOT_RUN
        assert result.warnings == ()

    def test_every_schema_difference_is_found_at_once(self, tmp_path: Path) -> None:
        path = tmp_path / "positions.csv"
        path.write_text("quantity,account,note\n5,A1,x\n")
        expected = qa.Schema(
            [
                ("account", pa.string()),
                ("quantity", pa.int64()),
                ("currency", pa.string()),
            ]
        )
        suite = qa.Suite(
            "positions",
            dataset=qa.sources.File(
                path, format=qa.formats.Csv(schema={"quantity": pa.int64()})
            ),
            delivery=qa.Delivery(
                availability=qa.delivery.File(), expected_schema=expected
            ),
            checks=[],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.delivery is not None
        assert result.delivery.expected_schema is not None
        assert [m.message for m in result.delivery.schema_mismatches] == [
            "missing column currency",
            "extra column note",
            "columns in the order quantity, account, not account, quantity",
        ]

    def test_a_table_partition_checks_only_its_rows(self) -> None:
        trades = InMemory(
            {
                "file_date": [
                    date(2026, 11, 11),
                    date(2026, 11, 12),
                    date(2026, 11, 12),
                ],
                "quantity": [-1, 5, 7],
            },
            name="trades",
        )
        suite = qa.Suite(
            "trades",
            dataset=trades,
            delivery=qa.Delivery(
                availability=qa.delivery.TablePartition(file_date=date(2026, 11, 12))
            ),
            checks=[Between("quantity", 0, None)],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.status is Status.PASSED
        assert result.row_count == 2
        assert result.where == "file_date is 2026-11-12"
        assert result.slice == {"file_date": date(2026, 11, 12)}
        assert result.delivery is not None
        assert result.delivery.parameters == {"file_date": date(2026, 11, 12)}

    def test_a_named_file_records_which_delivery_and_what_arrived(
        self, tmp_path: Path
    ) -> None:
        prices = tmp_path / "prices.csv"
        prices.write_bytes(b"price\n5\n")
        written = datetime(2026, 11, 12, 5, 0, tzinfo=UTC)
        os.utime(prices, (written.timestamp(), written.timestamp()))
        suite = qa.Suite(
            "prices",
            dataset=qa.sources.File(prices),
            delivery=qa.Delivery(
                availability=qa.delivery.File(month=date(2026, 11, 1))
            ),
            checks=[NotNull("price")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.delivery is not None
        assert result.delivery.key == "month=2026-11-01"
        assert result.delivery.written_at == written
        digest = hashlib.sha256(b"price\n5\n").hexdigest()
        assert result.delivery.data_version == f"sha256:{digest}"
        assert record.read(result.to_dict()) == result

    def test_only_a_whole_table_says_when_it_was_written_and_its_version(
        self,
    ) -> None:
        written = datetime(2026, 11, 12, 5, 0, tzinfo=UTC)

        def run_on(availability: qa.delivery.Table | qa.delivery.TablePartition) -> Any:
            trades = SQLiteDataset(pa.table({"month": ["2026-11"], "quantity": [5]}))
            trades.relation.snapshot = dataclasses.replace(
                trades.relation.snapshot,
                modified_at=written,
                fingerprint_kind=FingerprintKind.ETAG,
                fingerprint="v7",
                fingerprint_covers=FingerprintCovers.TABLE_METADATA,
            )
            suite = qa.Suite(
                "trades",
                dataset=trades,
                delivery=qa.Delivery(availability=availability),
                checks=[NotNull("quantity")],
            )
            return qa.run(suite, runtime=SQLiteRuntime()).delivery

        whole = run_on(qa.delivery.Table(month="2026-11"))
        part = run_on(qa.delivery.TablePartition(month="2026-11"))

        assert (whole.key, whole.written_at, whole.data_version) == (
            'month="2026-11"',
            written,
            "etag:v7",
        )
        # The table's last write and version are not the partition's.
        assert (part.key, part.written_at, part.data_version) == (
            'month="2026-11"',
            None,
            None,
        )

    def test_a_table_partition_without_rows_is_not_there(self) -> None:
        trades = SQLiteDataset(pa.table({"file_date": ["2026-11-11"], "quantity": [5]}))
        suite = qa.Suite(
            "trades",
            dataset=trades,
            delivery=qa.Delivery(
                availability=qa.delivery.TablePartition(file_date="2026-11-12")
            ),
            checks=[NotNull("quantity")],
        )

        result = qa.run(suite, runtime=SQLiteRuntime())

        assert trades.condition is not None
        assert result.status is Status.FAILED
        assert result.delivery is not None
        assert result.delivery.availability.message == (
            "no rows where file_date is '2026-11-12'"
        )
        assert result.row_count == 0
        assert result.checks[0].message == "the delivery is not there"

    def test_a_table_not_there_is_a_finding_and_other_read_failures_errors(
        self,
    ) -> None:
        class Opening:
            name = "trades"
            dialect = "sqlite"
            delivery_kind = "table"

            def __init__(self, error: Exception) -> None:
                self.error = error

            def open_sql(self, where: object = None) -> AbstractContextManager[Any]:
                raise self.error

        delivery = qa.Delivery(availability=qa.delivery.Table())

        def outcome(error: Exception) -> RunResult:
            suite = qa.Suite(
                "trades", dataset=Opening(error), delivery=delivery, checks=[]
            )
            return qa.run(suite, runtime=SQLiteRuntime())

        missing = outcome(DatasetNotFoundError("table not found"))
        denied = outcome(SourceError("no", error_type=ErrorType.PERMISSION_DENIED))

        assert missing.status is Status.FAILED
        assert missing.delivery is not None
        assert missing.delivery.availability.message == "table not found"
        assert denied.status is Status.ERROR
        assert denied.delivery is not None
        assert denied.delivery.status is Status.NOT_RUN
        assert record.read(denied.to_dict()) == denied

    def test_could_not_look_is_an_error_not_a_finding(self) -> None:
        class Unlookable:
            name = "prices.csv"
            delivery_kind = "file"

            def look(self) -> None:
                raise SourceError("denied", error_type=ErrorType.PERMISSION_DENIED)

            def snapshot(self) -> Snapshot:
                raise AssertionError("never read")

        suite = qa.Suite(
            "prices",
            dataset=Unlookable(),
            delivery=qa.Delivery(availability=qa.delivery.File()),
            checks=[NotNull("price")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.status is Status.ERROR
        assert result.error is not None
        assert result.error.type is ErrorType.PERMISSION_DENIED
        assert result.delivery is not None
        assert [
            (step.status, step.stopped_by) for step in result.delivery.steps.values()
        ] == [(Status.NOT_RUN, "run")] * 3

    def test_found_and_then_not_allowed_to_read_is_an_error_with_it_there(
        self,
    ) -> None:
        class Unreadable:
            name = "prices.csv"
            delivery_kind = "file"

            def look(self) -> Looked:
                return Looked("prices.csv", (SourceFile("prices.csv", 12),))

            def snapshot(self) -> Snapshot:
                raise SourceError("denied", error_type=ErrorType.PERMISSION_DENIED)

        suite = qa.Suite(
            "prices",
            dataset=Unreadable(),
            delivery=qa.Delivery(availability=qa.delivery.File()),
            checks=[NotNull("price")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.status is Status.ERROR
        assert result.delivery is not None
        assert [s.status for s in result.delivery.steps.values()] == [
            Status.PASSED,
            Status.NOT_RUN,
            Status.NOT_RUN,
        ]
        assert result.delivery.status is Status.NOT_RUN
        assert result.source is not None
        assert result.source.files == (SourceFile("prices.csv", 12),)
        assert result.checks[0].stopped_by == "run"

    def test_a_marker_its_column_cannot_hold_errors_that_columns_checks_alone(
        self,
    ) -> None:
        data = InMemory({"status": ["new", None], "price": [1.0, None]}, name="t")
        suite = qa.Suite(
            "t",
            dataset=data,
            checks=[NotNull("status"), NotNull("price")],
            missing=qa.Missing([qa.NAN], status=[-999]),
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        status, price = result.checks
        assert status.status is Status.ERROR
        assert status.error is not None
        assert "missing= marks -999 as missing in 'status'" in status.error.message
        assert price.status is Status.FAILED

    def test_a_column_missing_names_that_the_data_lacks_is_a_warning(self) -> None:
        data = InMemory({"price": [1.0, None]}, name="t")
        suite = qa.Suite(
            "t",
            dataset=data,
            checks=[NotNull("price")],
            missing=qa.Missing([qa.NAN], pirce=[-999]),
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        [warning] = result.warnings
        assert warning.type is ErrorType.INVALID_DEFINITION
        assert warning.details == {"column": "pirce"}
        assert "'pirce'" in warning.message
        assert result.checks[0].status is Status.FAILED

    def test_what_counted_as_missing_is_in_the_record(self) -> None:
        data = InMemory({"price": [1.0, None]}, name="t")
        missing = qa.Missing([], price=[-999])

        result = qa.run(
            qa.Suite("t", dataset=data, checks=[], missing=missing),
            runtime=PolarsRuntime(),
        )

        assert result.missing == missing
        assert result.to_dict()["run"]["missing"] == {
            "kinds": [],
            "columns": {"price": [{"value": "-999", "type": "integer"}]},
        }

    def test_every_run_lists_the_columns_it_read_as_the_checks_see_them(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "positions.csv"
        path.write_text("account,quantity\nA1,5\n")
        typed = qa.formats.Csv(schema={"quantity": pa.int64()})
        trades = InMemory({"day": [date(2026, 11, 12)], "n": [1.5]}, name="trades")

        from_file = qa.run(
            qa.Suite("p", dataset=qa.sources.File(path, format=typed), checks=[]),
            runtime=PolarsRuntime(),
        )
        in_memory = qa.run(
            qa.Suite("t", dataset=trades, checks=[]), runtime=PolarsRuntime()
        )

        assert from_file.source is not None
        assert [
            (c.column_name, c.ordinal_position, c.data_type)
            for c in from_file.source.columns
        ] == [("account", 1, "string"), ("quantity", 2, "int64")]
        assert in_memory.source is not None
        assert [(c.column_name, c.data_type) for c in in_memory.source.columns] == [
            ("day", "date32[day]"),
            ("n", "double"),
        ]
        assert in_memory.source.files == ()

    def test_a_delivery_not_there_says_where_the_run_looked(
        self, tmp_path: Path
    ) -> None:
        result = qa.run(
            qa.Suite(
                "positions",
                dataset=qa.sources.File(tmp_path / "positions.csv"),
                delivery=qa.Delivery(availability=qa.delivery.File()),
                checks=[NotNull("account")],
            ),
            runtime=PolarsRuntime(),
        )

        assert result.source is not None
        assert result.source.name == str(tmp_path / "positions.csv")
        assert (result.source.read, result.source.files) == (False, ())
        assert result.checks[0].stopped_by == "availability"

    def test_a_file_written_before_the_time_is_not_read(self, tmp_path: Path) -> None:
        path = tmp_path / "securities.csv"
        path.write_text("isin\nXS1\n")
        written = datetime(2026, 11, 12, 5, 0, tzinfo=UTC)
        os.utime(path, (written.timestamp(), written.timestamp()))
        since = datetime(2026, 11, 12, 6, 0, tzinfo=UTC)

        def outcome(since: datetime) -> RunResult:
            return qa.run(
                qa.Suite(
                    "securities",
                    dataset=qa.sources.File(path),
                    delivery=qa.Delivery(
                        availability=qa.delivery.FileChangedSince(since)
                    ),
                    checks=[NotNull("isin")],
                ),
                runtime=PolarsRuntime(),
            )

        late = outcome(since)
        on_time = outcome(written)

        assert late.status is Status.FAILED
        # Looked at, not read: where it looked and what it found.
        assert late.source is not None
        assert not late.source.read
        assert late.source.files[0].modified_at == written
        assert late.checks[0].stopped_by == "availability"
        assert late.delivery is not None
        assert on_time.status is Status.PASSED
        assert on_time.delivery is not None
        # The time says how to look, not which delivery it is.
        assert on_time.delivery.parameters == {}
        assert on_time.delivery.written_at == written

    def test_a_partition_column_the_table_lacks_is_said_of_the_adapter(self) -> None:
        trades = InMemory({"day": [date(2026, 11, 12)]}, name="trades")
        suite = qa.Suite(
            "trades",
            dataset=trades,
            delivery=qa.Delivery(
                availability=qa.delivery.TablePartition(file_date=date(2026, 11, 12))
            ),
            checks=[],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.error is not None
        assert result.error.type is ErrorType.NOT_FOUND
        assert result.error.message.startswith(
            "Could not read dataset 'trades': TablePartition: column 'file_date' "
            "not found."
        )

    @pytest.mark.parametrize(
        ("case", "step", "reason"),
        [
            ("no file", "availability", "file_missing"),
            ("a folder where a file should be", "availability", "path_not_file"),
            ("written before the time", "availability", "file_too_old"),
            ("no folder", "availability", "folder_missing"),
            ("an empty folder", "availability", "folder_empty"),
            ("no file matching the pattern", "availability", "files_missing"),
            ("no file for the day", "availability", "file_missing"),
            ("no rows for the day", "availability", "rows_missing"),
            ("no header", "readable", "data_invalid"),
            ("a short row", "readable", "data_invalid"),
            ("not utf-8", "readable", "data_invalid"),
            ("a quote never closed", "readable", "data_invalid"),
            ("not parquet", "readable", "data_invalid"),
            ("not a zip", "readable", "data_invalid"),
            ("a member from a damaged archive", "readable", "data_invalid"),
            ("no such member", "readable", "zip_member_missing"),
            ("two members", "readable", "zip_member_ambiguous"),
            ("files with other columns", "readable", "files_columns_mismatch"),
            ("a file with the layout's column", "readable", "layout_column_in_file"),
            ("a reader that names no reason", "readable", "data_invalid"),
            ("columns not as expected", "expected_schema", "columns_mismatch"),
            ("only a header", "rows", "rows_too_few"),
        ],
    )
    def test_a_delivery_that_fails_says_why_as_a_code(
        self, tmp_path: Path, case: str, step: str, reason: str
    ) -> None:
        result = qa.run(_delivery_that_fails(case, tmp_path), runtime=PolarsRuntime())

        assert result.status is Status.FAILED, result.error
        assert result.delivery is not None
        failed = result.delivery.steps[step]
        assert (failed.status, failed.reason) == (Status.FAILED, reason)
        assert result.delivery.failed_step == step
        assert {c.stopped_by for c in result.checks} <= {step}
        # The catalogue lists every fact a code's details may hold.
        assert set(failed.details) <= set(reasons.reason(reason).details)

    def test_a_csv_whose_quote_never_closes_is_not_read_as_fewer_rows(
        self, tmp_path: Path
    ) -> None:
        # From the 0.1.0 acceptance test: four records read as two, the rest
        # swallowed into one value, and every step and check passed.
        good, bad = tmp_path / "good.csv", tmp_path / "bad.csv"
        good.write_text('id,status\n1,Pass\n2,"Pass"\n3,Pass\n4,Pass\n')
        bad.write_text('id,status\n1,Pass\n2,"Pass\n3,Pass\n4,Pass\n')

        def suite(path: Path, delivery: qa.Delivery | None) -> qa.Suite:
            checks = [qa.rules.NotNull("id"), qa.rules.InSet("status", ["Pass"])]
            dataset = qa.sources.File(path)
            return qa.Suite("s", dataset=dataset, checks=checks, delivery=delivery)

        delivery = qa.Delivery(availability=qa.delivery.File())
        passed = qa.run(suite(good, delivery), runtime=PolarsRuntime())
        refused = qa.run(suite(bad, delivery), runtime=PolarsRuntime())
        without = qa.run(suite(bad, None), runtime=PolarsRuntime())

        assert (passed.status, passed.row_count) == (Status.PASSED, 4)
        assert refused.status is Status.FAILED
        assert refused.delivery is not None
        assert refused.delivery.failed_step == "readable"
        assert refused.delivery.readable.message == (
            "could not read the CSV: the quoted field that starts in row 3 is "
            "never closed"
        )
        assert refused.row_count is None
        assert {c.status for c in refused.checks} == {Status.NOT_RUN}
        # Without a delivery, the run could not read its data.
        assert without.status is Status.ERROR
        assert without.error is not None
        assert without.error.type is ErrorType.INVALID_DATA
        assert dict(without.error.details) == {"first_row": 3}


class _NoReason:
    """A reader that fails on bad data without naming why."""

    def read(self, path: Path) -> Any:
        raise SourceError("the bytes are not ours", error_type=ErrorType.INVALID_DATA)


def _delivery_that_fails(case: str, root: Path) -> qa.Suite:
    """A suite whose delivery fails in the way the case names."""
    day = date(2026, 11, 12)
    csv = root / "a.csv"
    folder = root / "folder"
    expected = qa.Schema([("id", pa.string())])
    file_suite = qa.delivery.File()
    dataset: Dataset
    availability: Any = file_suite
    match case:
        case "no file":
            dataset = qa.sources.File(csv)
        case "a folder where a file should be":
            folder.mkdir()
            dataset = qa.sources.File(folder, format="csv")
        case "written before the time":
            csv.write_text("id\n1\n")
            os.utime(csv, (0, 0))
            dataset = qa.sources.File(csv)
            availability = qa.delivery.FileChangedSince(
                datetime(2026, 1, 1, tzinfo=UTC)
            )
        case "no folder":
            dataset = qa.sources.Folder(folder, format="csv")
            availability = qa.delivery.Folder()
        case "an empty folder":
            folder.mkdir()
            dataset = qa.sources.Folder(folder, format="csv")
            availability = qa.delivery.Folder()
        case "no file matching the pattern":
            folder.mkdir()
            (folder / "notes.txt").write_text("x")
            dataset = qa.sources.Folder(folder, format="csv", files="*.csv")
            availability = qa.delivery.Folder()
        case "no file for the day":
            folder.mkdir()
            dataset = qa.sources.Folder(
                folder, format="csv", layout=qa.layouts.Names("p_{day:%Y%m%d}.csv")
            )
            availability = qa.delivery.FilePartition(day=day)
        case "no rows for the day":
            dataset = InMemory({"day": [date(2026, 11, 11)], "id": ["1"]}, name="t")
            availability = qa.delivery.TablePartition(day=day)
        case (
            "no header"
            | "only a header"
            | "a short row"
            | "not utf-8"
            | "a quote never closed"
        ):
            content = {
                "no header": b"",
                "only a header": b"id\n",
                "a short row": b"id,name\n1\n",
                "not utf-8": b"id\n\xff\n",
                "a quote never closed": b'id,name\n1,"a\n2,b\n',
            }[case]
            csv.write_bytes(content)
            dataset = qa.sources.File(csv)
        case "not parquet":
            (root / "a.parquet").write_bytes(b"not parquet")
            dataset = qa.sources.File(root / "a.parquet")
        case "not a zip":
            (root / "a.zip").write_bytes(b"not a zip")
            dataset = qa.sources.File(root / "a.zip")
        case "a member from a damaged archive":
            # A vendor's archive, named by the vendor, cut short in transfer.
            archive = archive_bytes({"a.csv": b"id\n1\n"})
            (root / "a.dat").write_bytes(archive[: len(archive) // 2])
            dataset = qa.sources.File(root / "a.dat", member="a.csv")
        case "no such member" | "two members":
            members = {"a.csv": b"id\n1\n", "b.csv": b"id\n2\n"}
            (root / "a.zip").write_bytes(archive_bytes(members))
            member = "c.csv" if case == "no such member" else None
            dataset = qa.sources.File(root / "a.zip", member=member)
        case "files with other columns":
            folder.mkdir()
            (folder / "a.csv").write_text("id\n1\n")
            (folder / "b.csv").write_text("code\n2\n")
            dataset = qa.sources.Folder(folder, format="csv")
            availability = qa.delivery.Folder()
        case "a file with the layout's column":
            (folder / "day=2026-11-12").mkdir(parents=True)
            (folder / "day=2026-11-12" / "a.csv").write_text("day,id\nx,1\n")
            dataset = qa.sources.Folder(
                folder, format="csv", layout=qa.layouts.Hive(day=pa.date32())
            )
            availability = qa.delivery.FilePartition(day=day)
        case "a reader that names no reason":
            csv.write_text("id\n1\n")
            dataset = qa.sources.File(csv, format=_NoReason())
        case "columns not as expected":
            csv.write_text("code\n1\n")
            dataset = qa.sources.File(csv)
            return qa.Suite(
                "orders",
                dataset=dataset,
                delivery=qa.Delivery(availability=file_suite, expected_schema=expected),
                checks=[],
            )
        case _:
            raise AssertionError(case)
    return qa.Suite(
        "orders",
        dataset=dataset,
        delivery=qa.Delivery(availability=availability),
        checks=[],
    )
