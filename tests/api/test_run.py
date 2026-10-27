import dataclasses
import uuid
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

import pyarrow as pa
import pyarrow.compute as pc
import pytest
from support.datasets import CountingDataset, NameOnlyDataset
from support.rules import MeanAtLeast
from support.runtime import RecordingRuntime
from support.sql import SQLiteRuntime
from support.text_report import section

import quollara as qa
from quollara import ChecksFailedError, RunResult, Severity, Status, Suite, run
from quollara import __version__ as version
from quollara.core import ir, typecheck
from quollara.core.dataset import Dataset, Snapshot, SnapshotDataset, take_snapshot
from quollara.core.errors import (
    ExecutionError,
    ExportError,
    SourceError,
    UnsupportedDatasetError,
)
from quollara.core.export import FailingRows
from quollara.core.result import FailingRowsResult, SnapshotInfo
from quollara.core.rule import Outcome, Requirement, Rule, Unit
from quollara.core.runtime import ComputeResult, Execution, Plan, Runtime
from quollara.rules import Between, NotNull, Satisfies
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

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome(passed=True)

    def describe(self) -> str:
        return "always passes"

    def failing_rows(self) -> ir.Expr:
        return ir.col("Ward")


def run_exporting(
    *checks: Rule, failures: qa.export.Memory, dataset: Dataset = LICENCES_WITH_PHONES
) -> qa.RunResult:
    suite = qa.Suite("business_licences", dataset=dataset, checks=checks)
    return qa.run(suite, failing_rows=failures)


class UnavailableDataset:
    """Dataset whose snapshot fails."""

    @property
    def name(self) -> str:
        return "failing"

    def snapshot(self) -> Snapshot:
        raise OSError("disk unavailable")


class ReleaseTracking:
    """The Polars runtime, noting when it lets go of what it read."""

    name = "release-tracking"

    def __init__(self) -> None:
        self.released = False
        self._polars = PolarsRuntime()

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        return self._tracked(self._polars.bind(dataset, where))

    @contextmanager
    def _tracked(
        self, binding: AbstractContextManager[Execution]
    ) -> Iterator[Execution]:
        with binding as execution:
            yield execution
        self.released = True


class ReceivedWhileHeld(qa.export.Memory):
    """Memory that notes whether the runtime still held the data on receipt."""

    def __init__(self, runtime: ReleaseTracking) -> None:
        super().__init__()
        self.runtime = runtime
        self.held_on_receipt: bool | None = None

    def _store(self, result: qa.RunResult, failing: FailingRows) -> Mapping[str, str]:
        self.held_on_receipt = not self.runtime.released
        return super()._store(result, failing)


class Unwritable(qa.export.Destination):
    """A destination whose writes fail, as a full disk would."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    @property
    def location(self) -> str:
        return "/full/disk/failures.parquet"

    def _store(self, result: qa.RunResult, failing: FailingRows) -> Mapping[str, str]:
        raise self.error

    def _load(self) -> FailingRows:
        raise AssertionError("nothing was ever stored")


class ForgetsWhatItLeftOut(qa.export.Memory):
    """Memory that keeps the rows but returns no record of left-out columns."""

    def __init__(self, returned: Any) -> None:
        super().__init__()
        self.returned = returned

    def _store(self, result: qa.RunResult, failing: FailingRows) -> Mapping[str, str]:
        super()._store(result, failing)
        return self.returned  # type: ignore[no-any-return]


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

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        raise UnsupportedDatasetError("refusing reads no snapshots")


class FailingRuntime:
    """Runtime that takes a snapshot, then fails as a whole."""

    name = "failing"

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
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
    return qa.run(qa.Suite("orders", dataset=dataset, checks=checks))


@dataclass(frozen=True)
class AmountsAboveZero(Rule):
    """A custom rule: where= needs nothing of it."""

    rule_type: ClassVar[str] = "amounts_above_zero"

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"bad": ir.count_where(ir.col("amount").le(0))}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        bad = values["bad"]
        return Outcome.within(bad, maximum=0, unit=Unit.COUNT, failing_count=bad)

    def describe(self) -> str:
        return "amount is above zero"


class TestRun:
    def test_one_overflowing_rule_preserves_other_rule_outcomes(self) -> None:
        failures = qa.export.Memory()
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
            failing_rows=failures,
        )
        assert [check.status for check in result.checks] == [
            qa.Status.ERROR,
            qa.Status.PASSED,
            qa.Status.FAILED,
        ]
        assert result.checks[2].failing_count == 1
        assert result.checks[0].error is not None
        assert "signed Int64" in result.checks[0].error

    def test_passing_check(self) -> None:
        rule = NotNull("Ward", mostly=0.75)

        check = run_checks(rule).check(rule)

        assert check.status is Status.PASSED
        assert check.check_id == "not_null:Ward"
        assert check.rule_type == "not_null"
        assert check.description == "Ward is present in at least 75% of rows"
        assert check.columns == ("Ward",)
        assert check.severity is Severity.ERROR
        assert (check.observed, check.unit, check.failing_count) == (
            0.75,
            Unit.SHARE,
            1,
        )
        assert check.required == Requirement(minimum=0.75)
        assert check.message == "1 of 4 rows are missing Ward"
        assert check.error is None

    def test_failing_check(self) -> None:
        check = run_checks(NotNull("Licence No.")).check("not_null:Licence No.")

        assert check.status is Status.FAILED
        assert (check.observed, check.failing_count) == (0.75, 1)
        assert check.required == Requirement(minimum=1.0)

    def test_violated_warning_is_warned_and_the_run_still_passes(self) -> None:
        result = run_checks(NotNull("Licence No.", severity=Severity.WARN))

        assert result.check("not_null:Licence No.").status is Status.WARNED
        assert result.passed

    def test_missing_column_is_an_error_for_that_check_only(self) -> None:
        result = run_checks(NotNull("Phone"), NotNull("Ward", mostly=0.5))

        assert [c.status for c in result.checks] == [Status.ERROR, Status.PASSED]
        assert result.check("not_null:Phone").error == "column 'Phone' not found"

    def test_a_literal_the_runtime_cannot_hold_is_an_error_for_that_check_only(
        self,
    ) -> None:
        beyond = Satisfies(ir.col("Ward").lt(2**130), name="beyond_128_bits")

        result = run_checks(beyond, NotNull("Ward", mostly=0.5))

        assert [c.status for c in result.checks] == [Status.ERROR, Status.PASSED]
        assert result.check(beyond).error == (
            "polars cannot represent the literal "
            "1361129467683753853853498429727072845824: "
            "integers must be between -2**127 and 2**127 - 1"
        )
        assert (result.read_error, result.runtime_error) == (None, None)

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
        self, rule: Rule, error: str
    ) -> None:
        result = run_checks(rule, NotNull("Ward", mostly=0.5))

        assert [c.status for c in result.checks] == [Status.ERROR, Status.PASSED]
        assert result.check(rule).error == error

    def test_the_authors_description_is_shown_and_the_rule_kept_as_its_definition(
        self,
    ) -> None:
        described = NotNull("Ward", mostly=0.75, description="each licence has a ward")

        check = run_checks(described, NotNull("Licence No.")).check(described)
        plain = run_checks(NotNull("Licence No.")).check("not_null:Licence No.")

        assert check.description == "each licence has a ward"
        assert check.definition == "Ward is present in at least 75% of rows"
        assert (
            plain.description == plain.definition == "Licence No. has no missing values"
        )

    def test_an_errored_check_keeps_the_authors_description(self) -> None:
        described = NotNull("Phone", description="each licence has a phone")

        check = run_checks(described).check(described)

        assert check.status is Status.ERROR
        assert check.description == "each licence has a phone"
        assert check.definition == "Phone has no missing values"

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
        assert result.snapshot is None
        assert [c.status for c in result.checks] == [Status.NOT_RUN, Status.NOT_RUN]
        assert {c.error for c in result.checks} == {None}
        assert result.read_error == "could not read dataset 'failing': disk unavailable"
        assert result.runtime_error is None
        assert result.status is Status.ERROR
        with pytest.raises(ChecksFailedError, match="read error: could not read"):
            result.raise_for_failures()

    def test_a_dataset_the_runtime_cannot_read_means_no_check_runs(self) -> None:
        result = run_checks(
            NotNull("Ward"), NotNull("Licence No."), dataset=NameOnlyDataset()
        )

        assert [c.status for c in result.checks] == [Status.NOT_RUN, Status.NOT_RUN]
        assert result.read_error == (
            "polars cannot read dataset 'orders': it reads a dataset by taking a "
            "snapshot of it, and NameOnlyDataset has no snapshot()"
        )
        assert (result.row_count, result.snapshot) == (None, None)
        with pytest.raises(ChecksFailedError):
            result.raise_for_failures()

    def test_a_runtime_refuses_a_dataset_before_reading_it(self) -> None:
        dataset = CountingDataset({"Ward": [5, None]})

        result = run_checks(
            NotNull("Ward"), dataset=dataset, runtime=SnapshotRefusing()
        )

        assert result.read_error == "refusing reads no snapshots"
        assert result.check("not_null:Ward").status is Status.NOT_RUN
        assert dataset.snapshots == 0

    def test_a_source_error_is_reported_with_the_dataset_name(self) -> None:
        dataset = FailingDataset(SourceError("https://example.org/a.csv: HTTP 404"))

        result = run_checks(NotNull("Ward"), dataset=dataset)

        assert result.read_error == (
            "could not read dataset 'failing': https://example.org/a.csv: HTTP 404"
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

        assert result.read_error == "could not read dataset 'orders': 'token'"
        assert [c.status for c in result.checks] == [Status.NOT_RUN]

    def test_the_result_records_the_snapshot_that_was_checked(self) -> None:
        result = run_checks(NotNull("Ward"))

        snapshot = result.snapshot
        assert snapshot is not None
        assert snapshot.source == "in-memory dict"
        assert result.started_at <= snapshot.taken_at <= result.finished_at

    def test_a_run_takes_exactly_one_snapshot(self) -> None:
        dataset = CountingDataset({"Ward": [5, None]})

        run_checks(NotNull("Ward"), NotNull("Ward", name="ward_again"), dataset=dataset)

        assert dataset.snapshots == 1

    def test_the_snapshot_is_recorded_even_when_the_runtime_fails(self) -> None:
        result = run_checks(NotNull("Ward"), runtime=FailingRuntime())

        assert result.snapshot is not None
        assert result.snapshot.source == "in-memory dict"

    def test_runtime_failure_means_no_check_runs(self) -> None:
        result = run_checks(NotNull("Ward"), runtime=FailingRuntime())

        assert result.check("not_null:Ward").status is Status.NOT_RUN
        assert result.runtime_error == "out of memory"
        assert result.read_error is None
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
        error = result.read_error if stage == "source" else result.runtime_error
        assert error is not None
        said = "read error" if stage == "source" else "runtime error"
        with pytest.raises(ChecksFailedError, match=said):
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
    def test_type_errors_read_as_they_always_have(
        self, check: Rule, error: str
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

    def test_counts_stay_in_the_result_and_rows_go_to_the_destination(self) -> None:
        failures = qa.export.Memory()

        result = run_exporting(qa.rules.NotNull("Business Phone"), failures=failures)

        check = result.check("not_null:Business Phone")
        assert (check.failing_count, check.exported_rows) == (3, 3)
        assert result.failing_rows == FailingRowsResult("memory", rows=3)
        assert failures.run_id == result.run_id
        assert failures.for_check(check.check_id).column(
            "Business Phone"
        ).to_pylist() == [
            None,
            None,
            None,
        ]

    def test_exported_rows_respect_the_limit(self) -> None:
        failures = qa.export.Memory(limit=2)

        result = run_exporting(qa.rules.NotNull("Business Phone"), failures=failures)

        assert result.check("not_null:Business Phone").exported_rows == 2
        assert failures.for_check("not_null:Business Phone").column(
            "Ward"
        ).to_pylist() == [
            25,
            None,
        ]

    def test_passing_check_exports_the_rows_it_tolerated(self) -> None:
        failures = qa.export.Memory()
        rule = qa.rules.NotNull("Licence No.", mostly=0.5)

        result = run_exporting(rule, failures=failures)

        assert result.check(rule).status is qa.Status.PASSED
        assert failures.for_check(rule).num_rows == 2

    def test_all_combines_checks_with_reasons_in_suite_order(self) -> None:
        failures = qa.export.Memory()

        run_exporting(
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
        failures = qa.export.Memory()
        table = pa.table({"Ward": [5, 25]}).drop_columns(["Ward"])
        never = Satisfies(ir.lit(False), name="never")

        result = qa.run(
            qa.Suite("s", dataset=InMemory(table), checks=[never]),
            failing_rows=failures,
        )

        assert result.check(never).exported_rows == 2
        assert failures.for_check(never).num_rows == 2
        assert failures.all().column("failed_checks").to_pylist() == [
            ["never"],
            ["never"],
        ]

    def test_rows_can_be_found_by_name(self) -> None:
        failures = qa.export.Memory()

        run_exporting(qa.rules.NotNull("Ward", name="ward_present"), failures=failures)

        assert failures.for_check("ward_present").num_rows == 1

    def test_missing_column_exports_nothing_for_that_check(self) -> None:
        failures = qa.export.Memory()

        result = run_exporting(
            qa.rules.NotNull("Phone"), qa.rules.NotNull("Ward"), failures=failures
        )

        phone = result.check("not_null:Phone")
        assert phone.status is qa.Status.ERROR
        assert phone.error == "column 'Phone' not found"
        assert phone.exported_rows is None
        assert failures.check_ids == ("not_null:Ward",)

    def test_a_failing_row_condition_that_cannot_run_makes_the_check_an_error(
        self,
    ) -> None:
        failures = qa.export.Memory()

        result = run_exporting(IllTypedCondition(), failures=failures)

        check = result.check("ill_typed_condition")
        assert check.status is qa.Status.ERROR
        assert check.error == (
            "could not find the failing rows: "
            "failing_rows expects a boolean, but col('Ward') is int64"
        )

    def test_a_rerun_replaces_the_held_rows(self) -> None:
        failures = qa.export.Memory()
        run_exporting(qa.rules.NotNull("Ward"), failures=failures)

        second = run_exporting(qa.rules.NotNull("Licence No."), failures=failures)

        assert failures.run_id == second.run_id
        assert failures.check_ids == ("not_null:Licence No.",)

    def test_without_a_destination_no_rows_are_captured(self) -> None:
        runtime = RecordingRuntime()
        suite = qa.Suite(
            "s", dataset=LICENCES_WITH_PHONES, checks=[qa.rules.NotNull("Ward")]
        )

        result = qa.run(suite, runtime=runtime)

        assert dict(runtime.plans[0].failing_rows) == {}
        assert result.failing_rows is None
        assert result.check("not_null:Ward").exported_rows is None

    @pytest.mark.parametrize(
        "dataset",
        [UnavailableDataset(), NameOnlyDataset()],
        ids=["source fails", "runtime cannot read"],
    )
    def test_a_run_that_read_nothing_leaves_the_saved_rows_alone(
        self, dataset: Dataset
    ) -> None:
        failures = qa.export.Memory()
        first = run_exporting(qa.rules.NotNull("Ward"), failures=failures)

        result = run_exporting(
            qa.rules.NotNull("Ward"), failures=failures, dataset=dataset
        )

        assert result.read_error is not None
        assert result.check("not_null:Ward").status is qa.Status.NOT_RUN
        assert result.failing_rows == FailingRowsResult("memory")
        assert failures.run_id == first.run_id
        assert failures.for_check("not_null:Ward").column("Ward").to_pylist() == [None]

    def test_failing_rows_are_exported_before_the_runtime_lets_go_of_the_data(
        self,
    ) -> None:
        runtime = ReleaseTracking()
        failures = ReceivedWhileHeld(runtime)
        suite = qa.Suite(
            "licences", dataset=LICENCES_WITH_PHONES, checks=[qa.rules.NotNull("Ward")]
        )

        result = qa.run(suite, runtime=runtime, failing_rows=failures)

        assert failures.held_on_receipt is True
        assert runtime.released
        assert result.check("not_null:Ward").exported_rows == 1

    def test_to_dict_records_where_rows_went_and_how_many(self) -> None:
        failures = qa.export.Memory()

        data = run_exporting(qa.rules.NotNull("Ward"), failures=failures).to_dict()

        assert data["failing_rows"] == {
            "location": "memory",
            "rows": 1,
            "error": None,
            "left_out": {},
        }
        assert data["checks"][0]["exported_rows"] == 1

    @pytest.mark.parametrize(
        "error",
        [ExportError("disk full"), RuntimeError("disk full")],
        ids=["export error", "unexpected exception"],
    )
    def test_a_failed_write_leaves_the_checks_results_alone(
        self, error: Exception
    ) -> None:
        suite = qa.Suite(
            "s",
            dataset=LICENCES_WITH_PHONES,
            checks=[qa.rules.NotNull("Ward"), MeanAtLeast("Ward")],
        )

        result = qa.run(suite, failing_rows=Unwritable(error))

        not_null = result.check("not_null:Ward")
        assert (not_null.status, not_null.error) == (qa.Status.FAILED, None)
        assert not_null.failing_count == 1
        assert not_null.exported_rows is None
        assert result.check("mean_at_least:Ward").status is qa.Status.PASSED
        assert result.failing_rows == FailingRowsResult(
            "/full/disk/failures.parquet",
            error="could not write failing rows to /full/disk/failures.parquet: "
            "disk full",
        )
        assert result.status is qa.Status.ERROR
        with pytest.raises(qa.ChecksFailedError, match="failing rows not saved"):
            result.raise_for_failures()

    @pytest.mark.parametrize(
        ("returned", "named"),
        [(None, "NoneType"), (["Ward"], "list"), ({"Ward": 1}, "dict")],
        ids=["nothing", "not a mapping", "reasons not text"],
    )
    def test_a_destination_that_returns_no_left_out_columns_did_not_save(
        self, returned: Any, named: str
    ) -> None:
        suite = qa.Suite(
            "s", dataset=LICENCES_WITH_PHONES, checks=[qa.rules.NotNull("Ward")]
        )

        result = qa.run(suite, failing_rows=ForgetsWhatItLeftOut(returned))

        check = result.check("not_null:Ward")
        assert (check.status, check.failing_count) == (qa.Status.FAILED, 1)
        assert check.exported_rows is None
        assert result.failing_rows == FailingRowsResult(
            "memory",
            error=f"ForgetsWhatItLeftOut returned {named} for the columns it left "
            "out; it must return a mapping of column names to why, empty if it "
            "kept every column",
        )
        assert result.status is qa.Status.ERROR

    @pytest.mark.parametrize("with_checks", [False, True])
    def test_a_real_failed_write_is_visible_without_row_level_checks(
        self, tmp_path: Path, with_checks: bool
    ) -> None:
        blocked = tmp_path / "<blocked>"
        blocked.write_text("A file cannot also be an output directory.")
        suite = qa.Suite(
            "licences",
            dataset=LICENCES_WITH_PHONES,
            checks=[MeanAtLeast("Ward")] if with_checks else [],
        )

        result = qa.run(suite, failing_rows=qa.export.Parquet(blocked / "rows.parquet"))

        assert result.status is qa.Status.ERROR
        assert not result.passed
        assert result.failing_rows is not None
        error = result.failing_rows.error
        assert error is not None
        assert "could not write failing rows" in error
        assert str(blocked) in error
        assert result.status_counts[qa.Status.ERROR] == 0
        if with_checks:
            assert result.check("mean_at_least:Ward").observed == 10.0
            assert result.check("mean_at_least:Ward").status is qa.Status.PASSED
        with pytest.raises(qa.ChecksFailedError, match="could not write failing rows"):
            result.raise_for_failures()

        # A run-level failure must remain visible in every public reporting format.
        assert result.to_dict()["failing_rows"]["error"] == error
        assert section(qa.report.to_text(result, width=2000), "Failing rows") == {
            "Error": error
        }
        assert escape(error) in qa.report.to_html(result)
        assert '"status": "error"' in qa.report.to_json(result)

    @pytest.mark.parametrize("fails", [False, True])
    def test_finish_time_includes_successful_and_failed_destination_writes(
        self,
        fails: bool,
    ) -> None:
        now = datetime(2026, 10, 20, tzinfo=UTC)
        started = now

        class TimedMemory(qa.export.Memory):
            def _store(
                self, result: qa.RunResult, failing: FailingRows
            ) -> Mapping[str, str]:
                nonlocal now
                left_out = super()._store(result, failing)
                now += timedelta(seconds=7)
                if fails:
                    raise ExportError("disk unavailable")
                return left_out

        with patch("quollara.api._utc_now", autospec=True, side_effect=lambda: now):
            result = run_exporting(MeanAtLeast("Ward"), failures=TimedMemory())

        assert result.started_at == started
        assert result.finished_at == now
        assert result.duration == timedelta(seconds=7)
        assert result.to_dict()["duration_seconds"] == 7
        assert result.passed is not fails

    def test_a_run_that_read_nothing_does_not_try_to_write(self) -> None:
        suite = qa.Suite("unreadable", dataset=UnavailableDataset(), checks=[])

        result = qa.run(suite, failing_rows=Unwritable(ExportError("disk full")))

        assert result.read_error is not None
        assert "disk unavailable" in result.read_error
        assert result.failing_rows == FailingRowsResult("/full/disk/failures.parquet")
        with pytest.raises(qa.ChecksFailedError) as excinfo:
            result.raise_for_failures()
        assert "disk unavailable" in str(excinfo.value)
        assert "disk full" not in str(excinfo.value)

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
                check.failing_count,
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
        assert (check.failing_count, check.skipped, check.applies_to) == (0, 1, 2)

    def test_failing_rows_are_the_rows_in_scope_that_fail(self) -> None:
        failures = qa.export.Memory()
        rule = qa.rules.NotNull("amount", where=PAID)
        suite = qa.Suite(
            "orders", dataset=qa.sources.InMemory(ORDER_TABLE), checks=[rule]
        )

        qa.run(suite, failing_rows=failures)

        assert failures.for_check(rule).column("order_id").to_pylist() == [2]

    def test_an_empty_scope_has_nothing_to_check(self) -> None:
        lost = ir.col("status").eq("lost")
        check = run_on_orders(qa.rules.NotNull("amount", where=lost)).checks[0]

        assert check.status is qa.Status.PASSED
        assert (check.applies_to, check.message) == (0, "no rows to check")

    @pytest.mark.parametrize(
        ("where", "error"),
        [
            (ir.col("amount"), "where= expects a boolean, but col('amount') is double"),
            (ir.col("state").eq("paid"), "where=: column 'state' not found"),
        ],
        ids=["not-boolean", "missing-column"],
    )
    def test_a_filter_that_cannot_be_computed_is_an_error_that_names_where(
        self, where: ir.Expr, error: str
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

        assert first.description == "amount is at least 0.01, where status is 'paid'"
        assert second.description == "a paid order costs something"
        assert second.definition == "amount is at least 0.01, where status is 'paid'"

    def test_the_filter_does_not_change_the_check_id_or_its_columns(self) -> None:
        check = run_on_orders(qa.rules.NotNull("amount", where=PAID)).checks[0]

        assert (check.check_id, check.columns) == ("not_null:amount", ("amount",))

    def test_a_custom_rule_takes_where_too(self) -> None:
        whole = run_on_orders(AmountsAboveZero()).checks[0]
        new = run_on_orders(AmountsAboveZero(where=ir.col("status").eq("new"))).checks[
            0
        ]

        assert (whole.failing_count, new.failing_count) == (1, 0)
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

        selected = qa.run(suite)
        on_subset = run_on_orders(rule, data=PAID_ORDERS)

        assert selected.row_count == on_subset.row_count == 4
        assert [c.to_dict() for c in selected.checks] == [
            c.to_dict() for c in on_subset.checks
        ]

    def test_failing_rows_come_from_the_rows_a_suite_where_selects(self) -> None:
        failures = qa.export.Memory()
        rule = qa.rules.NotNull("amount")
        dataset = qa.sources.InMemory(ORDER_TABLE, name="orders")
        suite = qa.Suite("orders", dataset=dataset, where=PAID, checks=[rule])

        qa.run(suite, failing_rows=failures)

        assert failures.for_check(rule).column("order_id").to_pylist() == [2]

    def test_the_result_and_its_reports_say_which_rows_were_checked(self) -> None:
        dataset = qa.sources.InMemory(ORDER_TABLE, name="orders")
        rule = qa.rules.NotNull("amount")
        suite = qa.Suite("orders", dataset=dataset, where=PAID, checks=[rule])

        result = qa.run(suite)
        every_row = run_on_orders(rule)

        assert (result.where, every_row.where) == ("status is 'paid'", None)
        assert result.to_dict()["where"] == "status is 'paid'"
        data = section(qa.report.to_text(result, width=2000), "Data")
        assert list(data)[:2] == ["Dataset", "Rows"]
        assert data["Rows"] == "where status is 'paid'"
        assert "Rows" not in section(qa.report.to_text(every_row), "Data")

    @pytest.mark.parametrize(
        ("where", "error"),
        [
            (ir.col("state").eq("paid"), "where=: column 'state' not found"),
            (ir.col("amount"), "where= expects a boolean, but col('amount') is double"),
        ],
        ids=["missing-column", "not-boolean"],
    )
    def test_a_suite_where_that_does_not_fit_the_data_is_a_read_error(
        self, where: ir.Expr, error: str
    ) -> None:
        dataset = qa.sources.InMemory(ORDER_TABLE, name="orders")
        rule = qa.rules.NotNull("amount")
        suite = qa.Suite("orders", dataset=dataset, where=where, checks=[rule])

        result = qa.run(suite)

        assert result.read_error == f"could not read dataset 'orders': {error}"
        assert result.status is qa.Status.ERROR
        assert [c.status for c in result.checks] == [qa.Status.NOT_RUN]
        assert result.row_count is None
