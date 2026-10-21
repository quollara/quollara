"""Failing-row export, end to end: rules, runner, runtime, and Memory."""

from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import patch

import pytest
from support.datasets import NameOnlyDataset
from support.rules import MeanAtLeast
from support.runtime import RecordingRuntime

import quollara as qa
from quollara.core import ir
from quollara.core.dataset import Dataset, Snapshot
from quollara.core.errors import ExportError
from quollara.core.export import FailingRows
from quollara.core.rule import Outcome, Rule
from quollara.core.runtime import Execution
from quollara.runtimes.polars import PolarsRuntime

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


def test_counts_stay_in_the_result_and_rows_go_to_the_destination() -> None:
    failures = qa.export.Memory()

    result = run_exporting(qa.rules.NotNull("Business Phone"), failures=failures)

    check = result.check("not_null:Business Phone")
    assert (check.failing_count, check.exported_rows) == (3, 3)
    assert result.exported_to == "memory"
    assert failures.run_id == result.run_id
    assert failures.for_check(check.check_id).column("Business Phone").to_pylist() == [
        None,
        None,
        None,
    ]


def test_exported_rows_respect_the_limit() -> None:
    failures = qa.export.Memory(limit=2)

    result = run_exporting(qa.rules.NotNull("Business Phone"), failures=failures)

    assert result.check("not_null:Business Phone").exported_rows == 2
    assert failures.for_check("not_null:Business Phone").column("Ward").to_pylist() == [
        25,
        None,
    ]


def test_passing_check_exports_the_rows_it_tolerated() -> None:
    failures = qa.export.Memory()
    rule = qa.rules.NotNull("Licence No.", mostly=0.5)

    result = run_exporting(rule, failures=failures)

    assert result.check(rule).status is qa.Status.PASSED
    assert failures.for_check(rule).num_rows == 2


def test_all_combines_checks_with_reasons_in_suite_order() -> None:
    failures = qa.export.Memory()

    run_exporting(
        qa.rules.NotNull("Licence No."), qa.rules.NotNull("Ward"), failures=failures
    )

    assert [row["failed_checks"] for row in failures.all().to_pylist()] == [
        ["not_null:Licence No."],
        ["not_null:Ward"],
        ["not_null:Licence No."],
    ]


def test_rows_can_be_found_by_name() -> None:
    failures = qa.export.Memory()

    run_exporting(qa.rules.NotNull("Ward", name="ward_present"), failures=failures)

    assert failures.for_check("ward_present").num_rows == 1


def test_missing_column_exports_nothing_for_that_check() -> None:
    failures = qa.export.Memory()

    result = run_exporting(
        qa.rules.NotNull("Phone"), qa.rules.NotNull("Ward"), failures=failures
    )

    phone = result.check("not_null:Phone")
    assert phone.status is qa.Status.ERROR
    assert phone.error == "column 'Phone' not found"
    assert phone.exported_rows is None
    assert failures.check_ids == ("not_null:Ward",)


def test_failed_export_makes_the_check_an_error() -> None:
    failures = qa.export.Memory()

    result = run_exporting(IllTypedCondition(), failures=failures)

    check = result.check("ill_typed_condition")
    assert check.status is qa.Status.ERROR
    assert check.error == (
        "could not export failing rows: "
        "failing_rows expects a boolean, but col('Ward') is int64"
    )


def test_a_rerun_replaces_the_held_rows() -> None:
    failures = qa.export.Memory()
    run_exporting(qa.rules.NotNull("Ward"), failures=failures)

    second = run_exporting(qa.rules.NotNull("Licence No."), failures=failures)

    assert failures.run_id == second.run_id
    assert failures.check_ids == ("not_null:Licence No.",)


def test_without_a_destination_no_rows_are_captured() -> None:
    runtime = RecordingRuntime()
    suite = qa.Suite(
        "s", dataset=LICENCES_WITH_PHONES, checks=[qa.rules.NotNull("Ward")]
    )

    result = qa.run(suite, runtime=runtime)

    assert dict(runtime.plans[0].failing_rows) == {}
    assert result.exported_to is None
    assert result.check("not_null:Ward").exported_rows is None


class UnavailableDataset:
    """Dataset whose snapshot fails."""

    @property
    def name(self) -> str:
        return "failing"

    def snapshot(self) -> Snapshot:
        raise OSError("disk unavailable")


def test_unreadable_dataset_exports_nothing() -> None:
    failures = qa.export.Memory()

    result = run_exporting(
        qa.rules.NotNull("Ward"), failures=failures, dataset=UnavailableDataset()
    )

    assert result.check("not_null:Ward").status is qa.Status.ERROR
    assert failures.run_id == result.run_id
    assert failures.check_ids == ()


def test_a_dataset_the_runtime_cannot_read_exports_nothing() -> None:
    failures = qa.export.Memory()

    result = run_exporting(
        qa.rules.NotNull("Ward"), failures=failures, dataset=NameOnlyDataset()
    )

    assert result.execution_error is not None
    assert result.check("not_null:Ward").status is qa.Status.ERROR
    assert failures.run_id == result.run_id
    assert failures.check_ids == ()


class ReleaseTracking:
    """The Polars runtime, noting when it lets go of what it read."""

    name = "release-tracking"

    def __init__(self) -> None:
        self.released = False
        self._polars = PolarsRuntime()

    def bind(self, dataset: Dataset) -> AbstractContextManager[Execution]:
        return self._tracked(self._polars.bind(dataset))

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

    def _store(self, result: qa.RunResult, failing: FailingRows) -> None:
        self.held_on_receipt = not self.runtime.released
        super()._store(result, failing)


def test_failing_rows_are_exported_before_the_runtime_lets_go_of_the_data() -> None:
    runtime = ReleaseTracking()
    failures = ReceivedWhileHeld(runtime)
    suite = qa.Suite(
        "licences", dataset=LICENCES_WITH_PHONES, checks=[qa.rules.NotNull("Ward")]
    )

    result = qa.run(suite, runtime=runtime, failing_rows=failures)

    assert failures.held_on_receipt is True
    assert runtime.released
    assert result.check("not_null:Ward").exported_rows == 1


def test_to_dict_records_where_rows_went_and_how_many() -> None:
    failures = qa.export.Memory()

    data = run_exporting(qa.rules.NotNull("Ward"), failures=failures).to_dict()

    assert data["exported_to"] == "memory"
    assert data["checks"][0]["exported_rows"] == 1


class Unwritable(qa.export.Destination):
    """A destination whose writes fail, as a full disk would."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    @property
    def location(self) -> str:
        return "/full/disk/failures.parquet"

    def _store(self, result: qa.RunResult, failing: FailingRows) -> None:
        raise self.error

    def _load(self) -> FailingRows:
        raise AssertionError("nothing was ever stored")


@pytest.mark.parametrize(
    "error",
    [ExportError("disk full"), RuntimeError("disk full")],
    ids=["export error", "unexpected exception"],
)
def test_a_failed_write_makes_exporting_checks_errors(error: Exception) -> None:
    suite = qa.Suite(
        "s",
        dataset=LICENCES_WITH_PHONES,
        checks=[qa.rules.NotNull("Ward"), MeanAtLeast("Ward")],
    )

    result = qa.run(suite, failing_rows=Unwritable(error))

    not_null = result.check("not_null:Ward")
    assert not_null.status is qa.Status.ERROR
    assert not_null.error == (
        "could not write failing rows to /full/disk/failures.parquet: disk full"
    )
    # What the check computed is kept, so the report still shows it.
    assert not_null.failing_count == 1
    assert not_null.message is not None
    assert not_null.exported_rows is None
    assert result.check("mean_at_least:Ward").status is qa.Status.PASSED
    assert result.exported_to is None
    with pytest.raises(qa.ChecksFailedError):
        result.raise_for_failures()


@pytest.mark.parametrize("with_checks", [False, True])
def test_a_real_failed_write_is_visible_without_row_level_checks(
    tmp_path: Path, with_checks: bool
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
    assert result.exported_to is None
    assert result.export_error is not None
    assert "could not write failing rows" in result.export_error
    assert str(blocked) in result.export_error
    assert result.status_counts[qa.Status.ERROR] == 0
    if with_checks:
        assert result.check("mean_at_least:Ward").observed == 10.0
        assert result.check("mean_at_least:Ward").status is qa.Status.PASSED
    with pytest.raises(qa.ChecksFailedError, match="could not write failing rows"):
        result.raise_for_failures()

    # A run-level failure must remain visible in every public reporting format.
    assert result.to_dict()["export_error"] == result.export_error
    assert "Export error" in qa.report.to_text(result)
    assert result.export_error in qa.report.to_text(result, width=2000)
    assert escape(result.export_error) in qa.report.to_html(result)
    assert '"status": "error"' in qa.report.to_json(result)
    assert '"export_error":' in qa.report.to_json(result)


@pytest.mark.parametrize("fails", [False, True])
def test_finish_time_includes_successful_and_failed_destination_writes(
    fails: bool,
) -> None:
    now = datetime(2026, 10, 20, tzinfo=UTC)
    started = now

    class TimedMemory(qa.export.Memory):
        def _store(self, result: qa.RunResult, failing: FailingRows) -> None:
            nonlocal now
            super()._store(result, failing)
            now += timedelta(seconds=7)
            if fails:
                raise ExportError("disk unavailable")

    with patch("quollara.api._utc_now", autospec=True, side_effect=lambda: now):
        result = run_exporting(MeanAtLeast("Ward"), failures=TimedMemory())

    assert result.started_at == started
    assert result.finished_at == now
    assert result.duration == timedelta(seconds=7)
    assert result.to_dict()["duration_seconds"] == 7
    assert result.passed is not fails


def test_execution_and_export_errors_are_both_kept() -> None:
    suite = qa.Suite("unreadable", dataset=UnavailableDataset(), checks=[])

    result = qa.run(suite, failing_rows=Unwritable(ExportError("disk full")))

    assert result.execution_error is not None
    assert "disk unavailable" in result.execution_error
    assert result.export_error is not None
    assert "disk full" in result.export_error
    with pytest.raises(qa.ChecksFailedError) as excinfo:
        result.raise_for_failures()
    assert "disk unavailable" in str(excinfo.value)
    assert "disk full" in str(excinfo.value)
