"""Failing-row export, end to end: rules, runner, runtime, and Memory."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import pyarrow as pa

import quollara as qa
from quollara.core import ir
from quollara.core.dataset import Dataset, Snapshot
from quollara.core.rule import Outcome, Rule
from quollara.core.runtime import ComputeResult, Plan
from quollara.runtimes.polars import PolarsRuntime

LICENCES = qa.sources.InMemory(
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


class RecordingRuntime:
    """Polars runtime that records the plans it is asked to compute."""

    name = "recording"

    def __init__(self) -> None:
        self.plans: list[Plan] = []
        self._polars = PolarsRuntime()

    def supports(self, node_type: type[ir.Node]) -> bool:
        return self._polars.supports(node_type)

    def compute(self, table: pa.Table, plan: Plan) -> ComputeResult:
        self.plans.append(plan)
        return self._polars.compute(table, plan)


def run(
    *checks: Rule, failures: qa.export.Memory, dataset: Dataset = LICENCES
) -> qa.RunResult:
    suite = qa.Suite("business_licences", dataset=dataset, checks=checks)
    return qa.run(suite, failing_rows=failures)


def test_counts_stay_in_the_result_and_rows_go_to_the_destination() -> None:
    failures = qa.export.Memory()

    result = run(qa.rules.NotNull("Business Phone"), failures=failures)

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

    result = run(qa.rules.NotNull("Business Phone"), failures=failures)

    assert result.check("not_null:Business Phone").exported_rows == 2
    assert failures.for_check("not_null:Business Phone").column("Ward").to_pylist() == [
        25,
        None,
    ]


def test_passing_check_exports_the_rows_it_tolerated() -> None:
    failures = qa.export.Memory()
    rule = qa.rules.NotNull("Licence No.", mostly=0.5)

    result = run(rule, failures=failures)

    assert result.check(rule).status is qa.Status.PASSED
    assert failures.for_check(rule).num_rows == 2


def test_all_combines_checks_with_reasons_in_suite_order() -> None:
    failures = qa.export.Memory()

    run(qa.rules.NotNull("Licence No."), qa.rules.NotNull("Ward"), failures=failures)

    assert [row["failed_checks"] for row in failures.all().to_pylist()] == [
        ["not_null:Licence No."],
        ["not_null:Ward"],
        ["not_null:Licence No."],
    ]


def test_rows_can_be_found_by_name() -> None:
    failures = qa.export.Memory()

    run(qa.rules.NotNull("Ward", name="ward_present"), failures=failures)

    assert failures.for_check("ward_present").num_rows == 1


def test_missing_column_exports_nothing_for_that_check() -> None:
    failures = qa.export.Memory()

    result = run(qa.rules.NotNull("Phone"), qa.rules.NotNull("Ward"), failures=failures)

    phone = result.check("not_null:Phone")
    assert phone.status is qa.Status.ERROR
    assert phone.error == "column 'Phone' not found"
    assert phone.exported_rows is None
    assert failures.check_ids == ("not_null:Ward",)


def test_failed_export_makes_the_check_an_error() -> None:
    failures = qa.export.Memory()

    result = run(IllTypedCondition(), failures=failures)

    check = result.check("ill_typed_condition")
    assert check.status is qa.Status.ERROR
    assert check.error == (
        "could not export failing rows: "
        "failing_rows expects a boolean, but col('Ward') is int64"
    )


def test_a_rerun_replaces_the_held_rows() -> None:
    failures = qa.export.Memory()
    run(qa.rules.NotNull("Ward"), failures=failures)

    second = run(qa.rules.NotNull("Licence No."), failures=failures)

    assert failures.run_id == second.run_id
    assert failures.check_ids == ("not_null:Licence No.",)


def test_without_a_destination_no_rows_are_captured() -> None:
    runtime = RecordingRuntime()
    suite = qa.Suite("s", dataset=LICENCES, checks=[qa.rules.NotNull("Ward")])

    result = qa.run(suite, runtime=runtime)

    assert dict(runtime.plans[0].failing_rows) == {}
    assert result.exported_to is None
    assert result.check("not_null:Ward").exported_rows is None


class FailingDataset:
    """Dataset whose snapshot fails."""

    @property
    def name(self) -> str:
        return "failing"

    def snapshot(self) -> Snapshot:
        raise OSError("disk unavailable")


def test_unreadable_dataset_exports_nothing() -> None:
    failures = qa.export.Memory()

    result = run(qa.rules.NotNull("Ward"), failures=failures, dataset=FailingDataset())

    assert result.check("not_null:Ward").status is qa.Status.ERROR
    assert failures.run_id == result.run_id
    assert failures.check_ids == ()


def test_to_dict_records_where_rows_went_and_how_many() -> None:
    failures = qa.export.Memory()

    data = run(qa.rules.NotNull("Ward"), failures=failures).to_dict()

    assert data["exported_to"] == "memory"
    assert data["checks"][0]["exported_rows"] == 1
