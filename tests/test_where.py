"""where=: every rule, limited to the rows a condition selects."""

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import pyarrow as pa
import pyarrow.compute as pc
import pytest

import quollara as qa
from quollara.core import ir
from quollara.core.rule import Outcome, Rule, Unit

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


def test_duplicates_are_counted_among_the_rows_in_scope() -> None:
    # Across all orders A and B repeat; among new orders nothing does.
    check = run_on_orders(
        qa.rules.Unique("sku", where=ir.col("status").eq("new"))
    ).checks[0]

    assert check.status is qa.Status.PASSED
    assert (check.failing_count, check.skipped, check.applies_to) == (0, 1, 2)


def test_failing_rows_are_the_rows_in_scope_that_fail() -> None:
    failures = qa.export.Memory()
    rule = qa.rules.NotNull("amount", where=PAID)
    suite = qa.Suite("orders", dataset=qa.sources.InMemory(ORDER_TABLE), checks=[rule])

    qa.run(suite, failing_rows=failures)

    assert failures.for_check(rule).column("order_id").to_pylist() == [2]


def test_an_empty_scope_has_nothing_to_check() -> None:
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
    where: ir.Expr, error: str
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


def test_the_generated_sentence_says_where_and_the_authors_words_stay() -> None:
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


def test_the_filter_does_not_change_the_check_id_or_its_columns() -> None:
    check = run_on_orders(qa.rules.NotNull("amount", where=PAID)).checks[0]

    assert (check.check_id, check.columns) == ("not_null:amount", ("amount",))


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


def test_a_custom_rule_takes_where_too() -> None:
    whole = run_on_orders(AmountsAboveZero()).checks[0]
    new = run_on_orders(AmountsAboveZero(where=ir.col("status").eq("new"))).checks[0]

    assert (whole.failing_count, new.failing_count) == (1, 0)
    assert new.applies_to == 2
