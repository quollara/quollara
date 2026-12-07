import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import polars as pl
import pytest

from quollara import Suite, SuiteDefinitionError
from quollara.core import ir
from quollara.core.rule import Outcome, Rule
from quollara.rules import NotNull
from quollara.sources import InMemory

LICENCES = InMemory({"Licence No.": ["B02-4741962", None]}, name="licences")


@dataclass(frozen=True)
class Broken(Rule):
    """A rule whose metrics cannot be built."""

    rule_type: ClassVar[str] = "broken"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        raise RuntimeError("boom")

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome(passed=True)

    def describe(self) -> str:
        return "never works"


@dataclass(frozen=True)
class Undescribable(Rule):
    """A rule that cannot describe itself."""

    rule_type: ClassVar[str] = "undescribable"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome(passed=True)

    def describe(self) -> str:
        raise KeyError("column")


@dataclass(frozen=True)
class Handmade(Rule):
    """A custom rule whose metrics and condition the test chooses."""

    rule_type: ClassVar[str] = "handmade"
    revision: ClassVar[int] = 1
    built: Any = None
    condition: Any = None

    def metrics(self) -> Mapping[str, ir.Agg]:
        return self.built if self.built is not None else {"rows": ir.row_count()}

    def failing_rows(self) -> ir.Expr | None:
        return self.condition  # type: ignore[no-any-return]

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome(passed=True)

    def describe(self) -> str:
        return "handmade"


class TestSuite:
    def test_missing_revision_requires_a_concrete_declaration(self) -> None:
        class NoRevision(Handmade):
            pass

        with pytest.raises(SuiteDefinitionError) as caught:
            Suite("orders", dataset=LICENCES, checks=[NoRevision()])
        assert str(caught.value) == (
            "checks[0] (handmade): NoRevision declares no revision of its own. Add "
            "revision: ClassVar[int] = 1 to the class, and raise it when evaluate() "
            "changes."
        )

    @pytest.mark.parametrize(
        ("unsupported", "kind"),
        [
            (lambda: None, "function"),
            (re.compile("PRIVATE_PATTERN"), "re.Pattern"),
            (pl.DataFrame({"PRIVATE": [1]}), "polars.dataframe.frame.DataFrame"),
        ],
        ids=["function", "compiled-pattern", "dataframe"],
    )
    def test_unsupported_declared_values_fail_at_suite_construction(
        self, unsupported: Any, kind: str
    ) -> None:
        @dataclass(frozen=True)
        class Opaque(Handmade):
            revision: ClassVar[int] = 1
            parameter: Any = None

        with pytest.raises(SuiteDefinitionError) as caught:
            Suite("orders", dataset=LICENCES, checks=[Opaque(parameter=unsupported)])
        assert str(caught.value).startswith(
            f"checks[0] (handmade): parameter is of type {kind}, which a check's "
            "definition cannot record."
        )
        assert "PRIVATE" not in str(caught.value)

    def test_checks_are_stored_as_a_tuple(self) -> None:
        checks = [NotNull("Licence No.")]

        suite = Suite("licences", dataset=LICENCES, checks=checks)

        assert suite.checks == (NotNull("Licence No."),)

    def test_empty_suite_is_allowed(self) -> None:
        assert Suite("licences", dataset=LICENCES, checks=[]).checks == ()

    def test_duplicate_check_ids_are_rejected(self) -> None:
        checks = [
            NotNull("Ward"),
            NotNull("Licence No."),
            NotNull("Licence No.", mostly=0.5),
        ]

        with pytest.raises(SuiteDefinitionError) as excinfo:
            Suite("licences", dataset=LICENCES, checks=checks)

        assert str(excinfo.value) == (
            "duplicate check ID 'not_null:Licence No.' (checks[1] and checks[2]); "
            "give one of them a name="
        )

    def test_name_resolves_duplicate_check_ids(self) -> None:
        checks = [
            NotNull("Licence No."),
            NotNull("Licence No.", mostly=0.5, name="licence_mostly_present"),
        ]

        suite = Suite("licences", dataset=LICENCES, checks=checks)

        assert [check.check_id for check in suite.checks] == [
            "not_null:Licence No.",
            "licence_mostly_present",
        ]

    def test_items_that_are_not_rules_are_rejected(self) -> None:
        with pytest.raises(TypeError, match=r"checks\[1\] is not a Rule: got str"):
            Suite("licences", dataset=LICENCES, checks=[NotNull("Ward"), "not_null"])  # type: ignore[list-item]

    @pytest.mark.parametrize(
        ("rule", "message"),
        [
            (Broken(), "checks[0] (broken) could not be defined: RuntimeError: boom"),
            (
                Undescribable(),
                "checks[0] (undescribable) could not be defined: KeyError: 'column'",
            ),
        ],
        ids=["metrics", "description"],
    )
    def test_a_rule_that_cannot_be_defined_is_rejected(
        self, rule: Rule, message: str
    ) -> None:
        with pytest.raises(SuiteDefinitionError) as excinfo:
            Suite("licences", dataset=LICENCES, checks=[rule])

        assert str(excinfo.value) == message

    def test_empty_name_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            Suite("", dataset=LICENCES, checks=[])

    def test_a_name_that_is_not_text_is_rejected(self) -> None:
        with pytest.raises(TypeError, match="suite name must be text, got int"):
            Suite(42, dataset=LICENCES, checks=[])  # type: ignore[arg-type]

    def test_a_dataset_name_that_is_not_text_is_rejected(self) -> None:
        dataset = InMemory({"Ward": [1]}, name=42)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="dataset name must be text, got int"):
            Suite("licences", dataset=dataset, checks=[])

    def test_a_check_name_that_is_not_text_is_rejected(self) -> None:
        check = NotNull("Ward", name=42)  # type: ignore[arg-type]
        with pytest.raises(
            SuiteDefinitionError,
            match=re.escape(
                "checks[0] (not_null): its ID must be non-empty text, got 42"
            ),
        ):
            Suite("licences", dataset=LICENCES, checks=[check])

    @pytest.mark.parametrize("description", ["", "   ", 42], ids=repr)
    def test_a_description_must_be_non_empty_text(self, description: object) -> None:
        checks = [NotNull("Licence No."), NotNull("Ward", description=description)]  # type: ignore[arg-type]

        with pytest.raises(SuiteDefinitionError) as excinfo:
            Suite("licences", dataset=LICENCES, checks=checks)

        assert str(excinfo.value) == (
            f"checks[1] (not_null:Ward): description must be non-empty text, "
            f"got {description!r}"
        )

    def test_a_description_is_kept_as_written(self) -> None:
        check = NotNull("Ward", description="  every licence is in a ward ")

        suite = Suite("licences", dataset=LICENCES, checks=[check])

        assert suite.checks[0].description == "  every licence is in a ward "

    @pytest.mark.parametrize(
        ("rule", "message"),
        [
            (
                Handmade(built={"paid": ir.CountWhere(ir.col("status") == "paid")}),  # type: ignore[arg-type,comparison-overlap]
                "checks[0] (handmade): metrics()['paid']: the predicate of "
                "count_where(False) is the bool False, not an IR expression; "
                "compare with .eq(), not ==",
            ),
            (
                Handmade(built={"paid": ir.col("status").eq("paid")}),
                "checks[0] (handmade): metrics()['paid']: col('status').eq('paid') "
                "is not an IR aggregation: it has one value for each row; "
                "aggregate it, such as with count_where() for a condition or "
                "mean() for a number",
            ),
            (
                Handmade(condition=ir.col("status") != "paid"),  # type: ignore[comparison-overlap]
                "checks[0] (handmade): failing_rows(): the bool True is not an IR "
                "expression; compare with .eq(), not ==",
            ),
            (
                Handmade(built=[ir.row_count()]),
                "checks[0] (handmade): metrics() returned a list, not a mapping of "
                "names to IR aggregations",
            ),
        ],
        ids=["bool-inside", "expression-as-metric", "bool-condition", "not-a-mapping"],
    )
    def test_a_rule_that_does_not_return_ir_is_rejected(
        self, rule: Rule, message: str
    ) -> None:
        with pytest.raises(SuiteDefinitionError) as excinfo:
            Suite("orders", dataset=LICENCES, checks=[rule])

        assert str(excinfo.value) == message

    def test_a_custom_rule_that_returns_ir_is_accepted(self) -> None:
        rule = Handmade(
            built={"paid": ir.count_where(ir.col("status").eq("paid"))},
            condition=ir.col("status").ne("paid"),
        )

        suite = Suite("orders", dataset=LICENCES, checks=[rule])

        assert suite.checks == (rule,)

    def test_a_where_that_is_not_a_condition_is_rejected(self) -> None:
        check = NotNull("amount", where=ir.col("status") == "paid")  # type: ignore[arg-type,comparison-overlap]

        with pytest.raises(SuiteDefinitionError) as excinfo:
            Suite("orders", dataset=LICENCES, checks=[check])

        assert str(excinfo.value) == (
            "checks[0] (not_null): where=: the bool False is not an IR expression; "
            "compare with .eq(), not =="
        )

    def test_the_same_check_with_two_filters_needs_a_name(self) -> None:
        paid, new = ir.col("status").eq("paid"), ir.col("status").eq("new")
        checks = [NotNull("amount", where=paid), NotNull("amount", where=new)]

        with pytest.raises(SuiteDefinitionError, match="duplicate check ID"):
            Suite("orders", dataset=LICENCES, checks=checks)
        named = [checks[0], NotNull("amount", where=new, name="new_amount")]
        assert len(Suite("orders", dataset=LICENCES, checks=named).checks) == 2

    def test_a_suite_where_that_is_not_a_condition_is_rejected(self) -> None:
        where = ir.col("day") == "2026-10-27"  # type: ignore[comparison-overlap]

        with pytest.raises(SuiteDefinitionError) as excinfo:
            Suite("orders", dataset=LICENCES, where=where, checks=[])  # type: ignore[arg-type]

        assert str(excinfo.value) == (
            "where=: the bool False is not an IR expression; compare with .eq(), not =="
        )

    @pytest.mark.parametrize(
        ("where", "operation"),
        [
            (~ir.is_duplicated(ir.col("id")), "is_duplicated"),
            (ir.col("a").gt(0) & (ir.col("a") + ir.col("b")).gt(0), "add"),
            (ir.col("sizes").list_all(lambda size: (size + 1).gt(1)), "add"),
            ((ir.col("a") / ir.col("b")).gt(1), "div"),
            (abs(ir.col("a")).lt(5), "abs"),
        ],
        ids=["is_duplicated", "nested add", "inside a list predicate", "div", "abs"],
    )
    def test_a_suite_where_must_decide_each_row_alone_and_never_fail(
        self, where: ir.Expr, operation: str
    ) -> None:
        with pytest.raises(SuiteDefinitionError, match=f"^where=: {operation} cannot"):
            Suite("orders", dataset=LICENCES, where=where, checks=[])

    def test_a_suite_where_is_kept(self) -> None:
        today = ir.col("day").eq("2026-10-27")

        suite = Suite("orders", dataset=LICENCES, where=today, checks=[])

        assert suite.where is today
