import dataclasses
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import pytest

from quollara.core import ir
from quollara.core.result import Severity
from quollara.core.rule import Outcome, Requirement, Rule, Unit
from quollara.rules import (
    Between,
    InSet,
    Matches,
    NotNull,
    RowCount,
    Satisfies,
    Unique,
)


@dataclass(frozen=True)
class NoNulls(Rule):
    """A column has no null values."""

    rule_type: ClassVar[str] = "no_nulls"
    column: str

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"nulls": ir.count_where(ir.col(self.column).is_null())}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        nulls = values["nulls"]
        return Outcome.within(nulls, maximum=0, unit=Unit.COUNT, failing_count=nulls)

    def describe(self) -> str:
        return f"{self.column} has no null values"


@dataclass(frozen=True)
class BothPresent(Rule):
    """Two columns are never null together."""

    rule_type: ClassVar[str] = "both_present"
    first: str
    second: str

    def metrics(self) -> Mapping[str, ir.Agg]:
        both = ir.col(self.first).is_null() & ir.col(self.second).is_null()
        return {"both_null": ir.count_where(both), "rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.passed_if(values["both_null"] == 0)

    def describe(self) -> str:
        return f"{self.first} and {self.second} are never both null"


@dataclass(frozen=True)
class NotEmpty(Rule):
    """The dataset has at least one row."""

    rule_type: ClassVar[str] = "not_empty"

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.passed_if(values["rows"] > 0, observed=values["rows"])

    def describe(self) -> str:
        return "the dataset is not empty"


@pytest.mark.parametrize(
    ("rule", "check_id"),
    [
        (NoNulls("Licence No."), "no_nulls:Licence No."),
        (BothPresent("b", "a"), "both_present:b,a"),
        (NotEmpty(), "not_empty"),
        (
            NoNulls("Licence No.", name="licence_number_present"),
            "licence_number_present",
        ),
    ],
)
def test_check_id_uses_name_or_rule_type_and_columns(rule: Rule, check_id: str) -> None:
    assert rule.check_id == check_id


def test_referenced_columns_come_from_metrics() -> None:
    assert BothPresent("b", "a").referenced_columns == ("b", "a")
    assert NotEmpty().referenced_columns == ()


def test_severity_defaults_to_error() -> None:
    assert NoNulls("a").severity is Severity.ERROR
    assert NoNulls("a", severity=Severity.WARN).severity is Severity.WARN


def test_base_fields_are_keyword_only() -> None:
    with pytest.raises(TypeError):
        NoNulls("a", "my_name")  # type: ignore[call-arg]


def test_rules_are_immutable_values() -> None:
    rule = NoNulls("a")

    with pytest.raises(dataclasses.FrozenInstanceError):
        rule.column = "b"  # type: ignore[misc]
    assert rule == NoNulls("a")
    assert hash(rule) == hash(NoNulls("a"))


def test_rule_without_all_abstract_methods_cannot_be_instantiated() -> None:
    @dataclass(frozen=True)
    class Incomplete(Rule):
        def metrics(self) -> Mapping[str, ir.Agg]:
            return {}

    with pytest.raises(TypeError, match="abstract"):
        Incomplete()  # type: ignore[abstract]


def test_evaluate_decides_from_metric_values() -> None:
    rule = NoNulls("a")

    assert rule.evaluate({"nulls": 0}) == Outcome(
        passed=True,
        observed=0,
        unit=Unit.COUNT,
        required=Requirement(maximum=0),
        failing_count=0,
    )
    assert not rule.evaluate({"nulls": 3}).passed


@pytest.mark.parametrize("condition", [True, False])
def test_passed_if_carries_condition_and_details(condition: bool) -> None:
    outcome = Outcome.passed_if(
        condition, observed=0.97, unit=Unit.SHARE, failing_count=12, message="m"
    )

    assert outcome == Outcome(
        passed=condition,
        observed=0.97,
        unit=Unit.SHARE,
        failing_count=12,
        message="m",
    )


def test_vacuous_pass_passes_without_observation() -> None:
    outcome = Outcome.vacuous_pass()

    assert outcome.passed
    assert outcome.observed is None
    assert outcome.message == "no values to check"


def test_an_outcome_skips_nothing_unless_it_says_so() -> None:
    outcome = Outcome.within(0.5, minimum=1, unit=Unit.SHARE)

    assert (outcome.skipped, outcome.missing_columns) == (None, ())


@pytest.mark.parametrize(
    "build",
    [
        lambda: Outcome.within(0.5, minimum=1, skipped=2, missing_columns=["quantity"]),
        lambda: Outcome.passed_if(True, skipped=2, missing_columns=["quantity"]),
        lambda: Outcome.vacuous_pass(skipped=2, missing_columns=["quantity"]),
    ],
    ids=["within", "passed_if", "vacuous_pass"],
)
def test_skipped_rows_are_recorded_with_their_missing_columns(
    build: Callable[[], Outcome],
) -> None:
    outcome = build()

    assert (outcome.skipped, outcome.missing_columns) == (2, ("quantity",))


@pytest.mark.parametrize(
    ("skipped", "missing_columns", "error", "message"),
    [
        (-1, (), ValueError, "skipped must be a non-negative integer, got -1"),
        (True, (), ValueError, "skipped must be a non-negative integer, got True"),
        (
            2,
            (),
            ValueError,
            "2 rows were skipped, so missing_columns must name the columns "
            "that were missing",
        ),
        (
            0,
            ("quantity",),
            ValueError,
            "missing_columns names the columns of skipped rows, but no rows "
            "were skipped",
        ),
        (
            1,
            "quantity",
            TypeError,
            "missing_columns must be a sequence of column names, got 'quantity'",
        ),
    ],
    ids=["negative", "bool", "no-columns", "columns-without-rows", "one-string"],
)
def test_skipped_rows_and_their_columns_must_agree(
    skipped: int, missing_columns: object, error: type[Exception], message: str
) -> None:
    with pytest.raises(error) as excinfo:
        Outcome(passed=True, skipped=skipped, missing_columns=missing_columns)  # type: ignore[arg-type]

    assert str(excinfo.value) == message


def test_rule_without_rule_type_cannot_be_instantiated() -> None:
    @dataclass(frozen=True)
    class Untyped(Rule):
        def metrics(self) -> Mapping[str, ir.Agg]:
            return {}

        def evaluate(self, values: Mapping[str, Any]) -> Outcome:
            return Outcome(passed=True)

        def describe(self) -> str:
            return "untyped"

    with pytest.raises(TypeError, match="Untyped must declare its rule type"):
        Untyped()


def test_intermediate_base_may_leave_rule_type_to_subclasses() -> None:
    @dataclass(frozen=True)
    class ColumnRule(Rule):
        column: str

        def metrics(self) -> Mapping[str, ir.Agg]:
            return {"rows": ir.count(ir.col(self.column))}

        def evaluate(self, values: Mapping[str, Any]) -> Outcome:
            return Outcome(passed=True)

        def describe(self) -> str:
            return self.column

    @dataclass(frozen=True)
    class Present(ColumnRule):
        rule_type: ClassVar[str] = "present"

    assert Present("a").check_id == "present:a"


def test_rules_have_no_row_level_condition_by_default() -> None:
    assert NotEmpty().failing_rows() is None


# The author's description


def test_a_rule_has_no_description_unless_given() -> None:
    assert NoNulls("a").description is None


@pytest.mark.parametrize(
    "rule",
    [
        NotNull("a", description="every order has an ID"),
        Unique("a", description="every order has an ID"),
        Matches("a", "^[A-Z]+$", description="every order has an ID"),
        InSet("a", ["x"], description="every order has an ID"),
        Between("a", 1, 9, description="every order has an ID"),
        RowCount(min=1, description="every order has an ID"),
        Satisfies(ir.col("a").gt(0), description="every order has an ID"),
    ],
    ids=lambda rule: rule.rule_type,
)
def test_every_built_in_rule_takes_a_description(rule: Rule) -> None:
    undescribed = dataclasses.replace(rule, description=None)

    assert rule.description == "every order has an ID"
    assert rule.check_id == undescribed.check_id
    assert rule.describe() == undescribed.describe()


def test_a_rule_applies_to_every_row_unless_given_where() -> None:
    assert NotNull("order_id").where is None


@pytest.mark.parametrize(
    "rule",
    [
        NotNull("a", where=ir.col("b").eq(1)),
        Unique("a", where=ir.col("b").eq(1)),
        Matches("a", "^x$", where=ir.col("b").eq(1)),
        InSet("a", ["x"], where=ir.col("b").eq(1)),
        Between("a", 1, 2, where=ir.col("b").eq(1)),
        RowCount(min=1, where=ir.col("b").eq(1)),
        Satisfies(ir.col("a").gt(0), where=ir.col("b").eq(1)),
    ],
    ids=lambda rule: rule.rule_type,
)
def test_every_built_in_rule_takes_where(rule: Rule) -> None:
    assert rule.where == ir.col("b").eq(1)


def test_where_is_keyword_only_part_of_the_value_and_not_of_the_id() -> None:
    paid = ir.col("status").eq("paid")

    assert NotNull("amount", where=paid) == NotNull("amount", where=paid)
    assert NotNull("amount", where=paid) != NotNull("amount")
    assert NotNull("amount", where=paid).check_id == "not_null:amount"
    with pytest.raises(TypeError):
        NotNull("amount", 1.0, None, Severity.ERROR, None, paid)  # type: ignore[call-arg]


def test_the_description_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        NotNull("a", 1.0, "every order has an ID")  # type: ignore[call-arg]


# Deciding by a range


@pytest.mark.parametrize(
    ("observed", "passed"),
    [(0.98, True), (1.0, True), (0.9799, False), (None, False)],
)
def test_within_passes_from_the_minimum_up(
    observed: float | None, passed: bool
) -> None:
    outcome = Outcome.within(observed, minimum=0.98, unit=Unit.SHARE, failing_count=2)

    assert outcome == Outcome(
        passed=passed,
        observed=observed,
        unit=Unit.SHARE,
        required=Requirement(minimum=0.98),
        failing_count=2,
    )


@pytest.mark.parametrize(
    ("observed", "passed"), [(9, False), (10, True), (20, True), (21, False)]
)
def test_within_includes_both_ends(observed: int, passed: bool) -> None:
    outcome = Outcome.within(observed, minimum=10, maximum=20, unit=Unit.COUNT)

    assert outcome.passed is passed


def test_within_needs_an_end() -> None:
    with pytest.raises(ValueError, match="needs a minimum, a maximum, or both"):
        Outcome.within(5)


def test_within_raises_for_a_value_it_cannot_compare() -> None:
    with pytest.raises(TypeError):
        Outcome.within("five", minimum=1)


@pytest.mark.parametrize(
    ("unit", "value"),
    [
        (Unit.SHARE, 1.5),
        (Unit.SHARE, -0.1),
        (Unit.SHARE, math.nan),
        (Unit.SHARE, "0.5"),
        (Unit.SHARE, True),
        (Unit.COUNT, -1),
        (Unit.COUNT, 2.0),
        (Unit.COUNT, True),
    ],
    ids=repr,
)
def test_values_must_fit_their_unit(unit: Unit, value: object) -> None:
    with pytest.raises(ValueError, match=f"is not a {unit.value}"):
        Outcome.passed_if(True, observed=value, unit=unit)  # type: ignore[arg-type]


def test_the_ends_of_a_range_must_fit_the_unit_too() -> None:
    with pytest.raises(ValueError, match=r"1\.5 is not a share"):
        Outcome.within(0.5, maximum=1.5, unit=Unit.SHARE)


def test_an_outcome_cannot_contradict_its_range() -> None:
    with pytest.raises(
        ValueError,
        match=r"passed is True, but the observed value 0\.5 is outside the required",
    ):
        Outcome(passed=True, observed=0.5, required=Requirement(minimum=0.85))
