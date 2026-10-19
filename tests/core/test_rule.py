import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import pytest

from quollara.core import ir
from quollara.core.results import Severity
from quollara.core.rule import Outcome, Rule


@dataclass(frozen=True)
class NoNulls(Rule):
    """A column has no null values."""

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

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.passed_if(values["rows"] > 0, observed=values["rows"])

    def describe(self) -> str:
        return "the dataset is not empty"


@dataclass(frozen=True)
class HTTPStatusValid(NotEmpty):
    """Acronym in the class name, to exercise kind derivation."""


@dataclass(frozen=True)
class Renamed(NotEmpty):
    """Sets its kind explicitly."""

    kind: ClassVar[str] = "custom_kind"


@pytest.mark.parametrize(
    ("rule_class", "kind"),
    [
        (NoNulls, "no_nulls"),
        (BothPresent, "both_present"),
        (HTTPStatusValid, "http_status_valid"),
        (Renamed, "custom_kind"),
    ],
)
def test_kind_is_derived_from_class_name_unless_set(
    rule_class: type[Rule], kind: str
) -> None:
    assert rule_class.kind == kind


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
def test_check_id_uses_name_or_kind_and_columns(rule: Rule, check_id: str) -> None:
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
