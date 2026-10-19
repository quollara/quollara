import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import pytest

from quollara.core import ir
from quollara.core.result import Severity
from quollara.core.rule import Outcome, Rule


@dataclass(frozen=True)
class NoNulls(Rule):
    """A column has no null values."""

    rule_type: ClassVar[str] = "no_nulls"
    column: str

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"nulls": ir.count_where(ir.col(self.column).is_null())}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        nulls = values["nulls"]
        return Outcome.passed_if(
            nulls == 0, observed=nulls, expected=0, failing_count=nulls
        )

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
        passed=True, observed=0, expected=0, failing_count=0
    )
    assert not rule.evaluate({"nulls": 3}).passed


@pytest.mark.parametrize("condition", [True, False])
def test_passed_if_carries_condition_and_details(condition: bool) -> None:
    outcome = Outcome.passed_if(
        condition, observed=0.97, expected=0.98, failing_count=12, message="m"
    )

    assert outcome == Outcome(
        passed=condition, observed=0.97, expected=0.98, failing_count=12, message="m"
    )


def test_vacuous_pass_passes_without_observation() -> None:
    outcome = Outcome.vacuous_pass()

    assert outcome.passed
    assert outcome.observed is None
    assert outcome.message == "no values to check"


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
