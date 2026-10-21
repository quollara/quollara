import uuid
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest
from support.datasets import CountingDataset, NameOnlyDataset
from support.runtime import RecordingRuntime

from quollara import ChecksFailedError, RunResult, Severity, Status, Suite, run
from quollara import __version__ as version
from quollara.core import ir, typecheck
from quollara.core.dataset import Dataset, Snapshot, SnapshotDataset, take_snapshot
from quollara.core.errors import ExecutionError, SourceError, UnsupportedDatasetError
from quollara.core.result import SnapshotInfo
from quollara.core.rule import Outcome, Requirement, Rule, Unit
from quollara.core.runtime import ComputeResult, Execution, Plan, Runtime
from quollara.rules import Between, NotNull, Satisfies
from quollara.sources import InMemory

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

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return True  # type: ignore[return-value]


@dataclass(frozen=True)
class Contradicting(Exploding):
    """A rule whose evaluate() claims a pass that its own range refutes."""

    rule_type: ClassVar[str] = "contradicting"

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome(passed=True, observed=0.5, required=Requirement(minimum=0.85))


@dataclass(frozen=True)
class MissingWardLimit(Rule):
    """A custom rule that permits at most two missing ward values."""

    rule_type: ClassVar[str] = "missing_ward_limit"

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"missing": ir.count_where(self.failing_rows())}

    def failing_rows(self) -> ir.Expr:
        return ir.col("Ward").is_null()

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        missing = values["missing"]
        return Outcome.within(
            missing, maximum=2, unit=Unit.COUNT, failing_count=missing
        )

    def describe(self) -> str:
        return "at most two ward values are missing"


@dataclass(frozen=True)
class SkipsMissingWards(Exploding):
    """A custom rule that skips the rows whose ward is missing, and says so."""

    rule_type: ClassVar[str] = "skips_missing_wards"

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"missing": ir.count_where(ir.col("Ward").is_null())}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        missing = values["missing"]
        return Outcome.passed_if(
            True, skipped=missing, missing_columns=["Ward"] if missing else []
        )


class FailingDataset:
    """Dataset whose snapshot raises the given exception."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    @property
    def name(self) -> str:
        return "failing"

    def snapshot(self) -> Snapshot:
        raise self.error


class SnapshotRefusing:
    """Runtime that accepts no dataset, so it reads none."""

    name = "refusing"

    def bind(self, dataset: Dataset) -> AbstractContextManager[Execution]:
        raise UnsupportedDatasetError("refusing reads no snapshots")


class FailingRuntime:
    """Runtime that takes a snapshot, then fails as a whole."""

    name = "failing"

    def bind(self, dataset: Dataset) -> AbstractContextManager[Execution]:
        if not isinstance(dataset, SnapshotDataset):
            raise UnsupportedDatasetError("failing reads snapshots only")
        return self._read(dataset)

    @contextmanager
    def _read(self, dataset: SnapshotDataset) -> Iterator[Execution]:
        snapshot = take_snapshot(dataset)
        yield OutOfMemory(snapshot.info, snapshot.table.schema)


@dataclass(frozen=True)
class OutOfMemory:
    """An execution that fails as a whole, after its snapshot was taken."""

    snapshot: SnapshotInfo
    schema: pa.Schema

    def compute(self, plan: Plan) -> ComputeResult:
        raise ExecutionError("out of memory")


@pytest.fixture
def mock_clock() -> Iterator[MagicMock]:
    with patch("quollara.api._utc_now", autospec=True) as clock:
        clock.side_effect = [STARTED, FINISHED]
        yield clock


def run_checks(
    *checks: Rule, dataset: Dataset = LICENCES, runtime: Runtime | None = None
) -> RunResult:
    suite = Suite("business_licences", dataset=dataset, checks=checks)
    return run(suite, runtime=runtime)


def test_passing_check() -> None:
    rule = NotNull("Ward", mostly=0.75)

    check = run_checks(rule).check(rule)

    assert check.status is Status.PASSED
    assert check.check_id == "not_null:Ward"
    assert check.rule_type == "not_null"
    assert check.description == "Ward is present in at least 75% of rows"
    assert check.columns == ("Ward",)
    assert check.severity is Severity.ERROR
    assert (check.observed, check.unit, check.failing_count) == (0.75, Unit.SHARE, 1)
    assert check.required == Requirement(minimum=0.75)
    assert check.message == "1 of 4 rows are missing Ward"
    assert check.error is None


def test_failing_check() -> None:
    check = run_checks(NotNull("Licence No.")).check("not_null:Licence No.")

    assert check.status is Status.FAILED
    assert (check.observed, check.failing_count) == (0.75, 1)
    assert check.required == Requirement(minimum=1.0)


def test_violated_warning_is_warned_and_the_run_still_passes() -> None:
    result = run_checks(NotNull("Licence No.", severity=Severity.WARN))

    assert result.check("not_null:Licence No.").status is Status.WARNED
    assert result.passed


def test_missing_column_is_an_error_for_that_check_only() -> None:
    result = run_checks(NotNull("Phone"), NotNull("Ward", mostly=0.5))

    assert [c.status for c in result.checks] == [Status.ERROR, Status.PASSED]
    assert result.check("not_null:Phone").error == "column 'Phone' not found"


def test_a_literal_the_runtime_cannot_hold_is_an_error_for_that_check_only() -> None:
    beyond = Satisfies(ir.col("Ward").lt(2**130), name="beyond_128_bits")

    result = run_checks(beyond, NotNull("Ward", mostly=0.5))

    assert [c.status for c in result.checks] == [Status.ERROR, Status.PASSED]
    assert result.check(beyond).error == (
        "polars cannot represent the literal "
        "1361129467683753853853498429727072845824: "
        "integers must be between -2**127 and 2**127 - 1"
    )
    assert result.execution_error is None


@pytest.mark.parametrize(
    ("rule", "error"),
    [
        (Exploding(), "evaluate raised KeyError: 'missing'"),
        (NotAnOutcome(), "evaluate returned bool, not an Outcome"),
        (
            Contradicting(),
            "evaluate raised ValueError: passed is True, but the observed value "
            "0.5 is outside the required range",
        ),
    ],
    ids=["raises", "wrong type", "contradicts its range"],
)
def test_misbehaving_rule_is_an_error_for_that_check_only(
    rule: Rule, error: str
) -> None:
    result = run_checks(rule, NotNull("Ward", mostly=0.5))

    assert [c.status for c in result.checks] == [Status.ERROR, Status.PASSED]
    assert result.check(rule).error == error


def test_the_authors_description_is_shown_and_the_rule_kept_as_its_definition() -> None:
    described = NotNull("Ward", mostly=0.75, description="each licence has a ward")

    check = run_checks(described, NotNull("Licence No.")).check(described)
    plain = run_checks(NotNull("Licence No.")).check("not_null:Licence No.")

    assert check.description == "each licence has a ward"
    assert check.definition == "Ward is present in at least 75% of rows"
    assert plain.description == plain.definition == "Licence No. has no missing values"


def test_an_errored_check_keeps_the_authors_description() -> None:
    described = NotNull("Phone", description="each licence has a phone")

    check = run_checks(described).check(described)

    assert check.status is Status.ERROR
    assert check.description == "each licence has a phone"
    assert check.definition == "Phone has no missing values"


def test_a_vacuous_pass_has_no_range() -> None:
    empty = InMemory(pa.table({"Ward": pa.array([], pa.int64())}), name="empty")

    check = run_checks(NotNull("Ward"), dataset=empty).check("not_null:Ward")

    assert check.status is Status.PASSED
    assert (check.observed, check.required) == (None, None)
    assert check.message == "no rows to check"


def test_the_range_and_unit_reach_the_result() -> None:
    check = run_checks(MissingWardLimit()).check("missing_ward_limit:Ward")

    assert check.status is Status.PASSED
    assert check.unit is Unit.COUNT
    assert check.observed == 1
    assert check.required == Requirement(maximum=2)


def test_the_rows_a_check_skipped_reach_the_result() -> None:
    check = run_checks(SkipsMissingWards()).check("skips_missing_wards:Ward")

    assert (check.skipped, check.missing_columns) == (1, ("Ward",))


def test_an_errored_check_skipped_nothing_it_can_report() -> None:
    gone = InMemory({"Licence No.": ["B02-4741962"]}, name="no wards")

    check = run_checks(SkipsMissingWards(), dataset=gone).check(
        "skips_missing_wards:Ward"
    )

    assert check.status is Status.ERROR
    assert (check.skipped, check.missing_columns) == (None, ())


def test_unreadable_dataset_makes_every_check_an_error() -> None:
    dataset = FailingDataset(OSError("disk unavailable"))

    result = run_checks(NotNull("Ward"), NotNull("Licence No."), dataset=dataset)

    assert result.row_count is None
    assert result.snapshot is None
    assert [c.status for c in result.checks] == [Status.ERROR, Status.ERROR]
    assert {c.error for c in result.checks} == {
        "could not read dataset 'failing': disk unavailable"
    }
    with pytest.raises(ChecksFailedError):
        result.raise_for_failures()


def test_a_dataset_the_runtime_cannot_read_makes_every_check_an_error() -> None:
    result = run_checks(
        NotNull("Ward"), NotNull("Licence No."), dataset=NameOnlyDataset()
    )

    message = (
        "polars cannot read dataset 'orders': it reads a dataset by taking a "
        "snapshot of it, and NameOnlyDataset has no snapshot()"
    )
    assert [c.status for c in result.checks] == [Status.ERROR, Status.ERROR]
    assert {c.error for c in result.checks} == {message}
    assert result.execution_error == message
    assert (result.row_count, result.snapshot) == (None, None)
    with pytest.raises(ChecksFailedError):
        result.raise_for_failures()


def test_a_runtime_refuses_a_dataset_before_reading_it() -> None:
    dataset = CountingDataset({"Ward": [5, None]})

    result = run_checks(NotNull("Ward"), dataset=dataset, runtime=SnapshotRefusing())

    assert result.check("not_null:Ward").error == "refusing reads no snapshots"
    assert dataset.snapshots == 0


def test_a_source_error_is_reported_with_the_dataset_name() -> None:
    dataset = FailingDataset(SourceError("https://example.org/a.csv: HTTP 404"))

    result = run_checks(NotNull("Ward"), dataset=dataset)

    assert result.check("not_null:Ward").error == (
        "could not read dataset 'failing': https://example.org/a.csv: HTTP 404"
    )


def test_the_result_records_the_snapshot_that_was_checked() -> None:
    result = run_checks(NotNull("Ward"))

    snapshot = result.snapshot
    assert snapshot is not None
    assert snapshot.source == "in-memory dict"
    assert result.started_at <= snapshot.taken_at <= result.finished_at


def test_a_run_takes_exactly_one_snapshot() -> None:
    dataset = CountingDataset({"Ward": [5, None]})

    run_checks(NotNull("Ward"), NotNull("Ward", name="ward_again"), dataset=dataset)

    assert dataset.snapshots == 1


def test_the_snapshot_is_recorded_even_when_the_runtime_fails() -> None:
    result = run_checks(NotNull("Ward"), runtime=FailingRuntime())

    assert result.snapshot is not None
    assert result.snapshot.source == "in-memory dict"


def test_runtime_failure_makes_every_check_an_error() -> None:
    result = run_checks(NotNull("Ward"), runtime=FailingRuntime())

    assert result.check("not_null:Ward").status is Status.ERROR
    assert result.check("not_null:Ward").error == "out of memory"
    assert result.runtime == "failing"


@pytest.mark.parametrize("stage", ["source", "runtime"])
def test_execution_failure_is_recorded_even_when_no_checks_are_defined(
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
    assert result.execution_error is not None
    with pytest.raises(ChecksFailedError, match="execution error"):
        result.raise_for_failures()


def test_the_runtime_is_handed_only_well_typed_keys() -> None:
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


ORDERS = InMemory({"quantity": [1, 2], "status": ["paid", "lost"]}, name="orders")


@pytest.mark.parametrize(
    ("check", "error"),
    [
        (
            Between("status", 1, 5, where=ir.col("missing").eq("x")),
            "where=: column 'missing' not found",
        ),
        (
            Between("status", 1, 5),
            "between cannot compare col('status') (string) with 1 (integer)",
        ),
        (
            Between("quantity", 1, 5, where=ir.col("quantity")),
            "where= expects a boolean, but col('quantity') is int64",
        ),
    ],
    ids=["broken_where_wins_over_own_error", "own_error", "where_not_boolean"],
)
def test_type_errors_read_as_they_always_have(check: Rule, error: str) -> None:
    result = run_checks(check, NotNull("quantity"), dataset=ORDERS)

    assert result.checks[0].error == error
    assert result.checks[1].status is Status.PASSED


def test_the_whole_suite_is_computed_in_one_call() -> None:
    runtime = RecordingRuntime()

    result = run_checks(NotNull("Ward"), NotNull("Licence No."), runtime=runtime)

    assert len(runtime.plans) == 1
    assert len(runtime.plans[0].metrics) == 4
    assert result.runtime == "recording"


def test_run_records_where_and_when_it_ran(mock_clock: MagicMock) -> None:
    result = run_checks(NotNull("Ward", mostly=0.5))

    assert uuid.UUID(result.run_id)
    assert result.suite == "business_licences"
    assert result.dataset == "licences"
    assert result.runtime == "polars"
    assert result.quollara_version == version
    assert (result.started_at, result.finished_at) == (STARTED, FINISHED)
    assert result.row_count == 4
    assert mock_clock.call_count == 2


def test_each_run_has_a_new_id() -> None:
    first, second = run_checks(NotNull("Ward")), run_checks(NotNull("Ward"))

    assert first.run_id != second.run_id
