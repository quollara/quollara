from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import pyarrow as pa

from quollara.core import ir
from quollara.core.capture import FailingRows
from quollara.core.missing import EMPTY, NAN, Missing
from quollara.core.planning import (
    CheckKeys,
    by_check_id,
    marked_plan,
    markers,
    plan_checks,
)
from quollara.core.rule import Outcome, Rule
from quollara.rules import NotNull

c = ir.col
TOTAL = c("a").add(c("b"))


@dataclass(frozen=True)
class PositiveTotals(Rule):
    """Counts the rows whose total is positive, and the invalid ones."""

    rule_type: ClassVar[str] = "positive_totals"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {
            "rows": ir.row_count(),
            "positive": ir.count_where(TOTAL.gt(0)),
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        return TOTAL.le(0)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.passed_if(values["positive"] == values["rows"])

    def describe(self) -> str:
        return "totals are positive"


class TestPlanChecks:
    def test_a_check_that_cannot_fail_is_planned_as_declared(self) -> None:
        plan = plan_checks([NotNull("a", where=c("b").gt(0))], failing_rows=True)

        assert plan.metrics == {
            "0.rows": ir.row_count(),
            "0.missing": ir.count_where(c("a").is_null()),
            "0:applies_to": ir.row_count(),
        }
        assert plan.failing_rows == {"0": c("a").is_null()}
        assert set(plan.scopes.values()) == {c("b").gt(0)}

    def test_a_check_leaves_out_and_counts_the_rows_its_expressions_fail_on(
        self,
    ) -> None:
        check = PositiveTotals(where=c("b").gt(0))

        plan = plan_checks([check], failing_rows=True)

        failure = ir.fails(TOTAL.gt(0), TOTAL.le(0))
        keys = CheckKeys(0)
        assert plan.metrics[keys.invalid] == ir.count_where(failure)
        assert plan.failing_rows[keys.invalid_rows] == failure
        # The rows it counts are those its where= selects.
        assert plan.scopes[keys.invalid] == c("b").gt(0)
        assert plan.scopes[keys.applies_to] == c("b").gt(0)
        # Its own keys read only its valid rows.
        for key in (keys.metric("rows"), keys.metric("positive"), keys.failing_rows):
            assert plan.scopes[key] == c("b").gt(0) & ~failure
        # count_invalid() is the run's to give.
        assert keys.metric("invalid") not in plan.metrics

    def test_a_where_that_can_fail_counts_the_rows_it_fails_on(self) -> None:
        plan = plan_checks([NotNull("a", where=TOTAL.gt(0))], failing_rows=False)

        keys = CheckKeys(0)
        assert plan.metrics[keys.invalid_where] == ir.count_where(ir.fails(TOTAL.gt(0)))
        assert keys.invalid_where not in plan.scopes
        assert keys.invalid not in plan.metrics
        assert plan.failing_rows == {}


class TestByCheckId:
    def test_invalid_rows_are_those_either_key_found_in_read_order(self) -> None:
        keys = CheckKeys(0)
        captured = FailingRows(
            rows=pa.table({"a": [1, 2, 3]}),
            indices={
                keys.failing_rows: pa.array([1], pa.int64()),
                keys.invalid_rows: pa.array([2], pa.int64()),
                keys.invalid_where_rows: pa.array([0, 2], pa.int64()),
            },
        )

        rows = by_check_id([NotNull("a", name="check")], captured)

        assert rows.check_ids == ("check",)
        assert rows.invalid["check"].to_pylist() == [0, 2]


class TestMarkers:
    def test_a_columns_definition_becomes_the_irs_markers(self) -> None:
        missing = Missing([NAN, EMPTY], price=[NAN, -999], status=["N/A"])

        assert markers(missing, "price") == ir.Markers(nan=True, values=(-999,))
        assert markers(missing, "status") == ir.Markers(values=("N/A",))
        assert markers(missing, "zone") == ir.Markers(nan=True, empty=True)


class TestMarkedPlan:
    def test_every_metric_condition_and_scope_sees_the_suites_markers(self) -> None:
        rule = NotNull("price", where=ir.col("status").eq("open"))
        plan = plan_checks([rule], failing_rows=True)
        missing = Missing([], price=[-999])

        marked = marked_plan(plan, missing)

        nodes = [*marked.metrics.values(), *marked.failing_rows.values()]
        nodes += list(marked.scopes.values())
        found = ir.column_markers(*nodes)
        assert found == {"price": ir.Markers(values=(-999,))}
        assert marked.failing_rows_limit == plan.failing_rows_limit
        assert plan == plan_checks([rule], failing_rows=True)
