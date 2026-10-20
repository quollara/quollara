from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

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

    def metrics(self) -> Mapping[str, ir.Agg]:
        raise RuntimeError("boom")

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome(passed=True)

    def describe(self) -> str:
        return "never works"


def test_checks_are_stored_as_a_tuple() -> None:
    checks = [NotNull("Licence No.")]

    suite = Suite("licences", dataset=LICENCES, checks=checks)

    assert suite.checks == (NotNull("Licence No."),)


def test_empty_suite_is_allowed() -> None:
    assert Suite("licences", dataset=LICENCES, checks=[]).checks == ()


def test_duplicate_check_ids_are_rejected() -> None:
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


def test_name_resolves_duplicate_check_ids() -> None:
    checks = [
        NotNull("Licence No."),
        NotNull("Licence No.", mostly=0.5, name="licence_mostly_present"),
    ]

    suite = Suite("licences", dataset=LICENCES, checks=checks)

    assert [check.check_id for check in suite.checks] == [
        "not_null:Licence No.",
        "licence_mostly_present",
    ]


def test_items_that_are_not_rules_are_rejected() -> None:
    with pytest.raises(TypeError, match=r"checks\[1\] is a str, not a Rule"):
        Suite("licences", dataset=LICENCES, checks=[NotNull("Ward"), "not_null"])  # type: ignore[list-item]


def test_rule_that_cannot_build_its_metrics_is_rejected() -> None:
    with pytest.raises(SuiteDefinitionError) as excinfo:
        Suite("licences", dataset=LICENCES, checks=[Broken()])

    assert str(excinfo.value) == (
        "checks[0] (broken) could not be defined: RuntimeError: boom"
    )


def test_empty_name_is_rejected() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        Suite("", dataset=LICENCES, checks=[])


@pytest.mark.parametrize("description", ["", "   ", 42], ids=repr)
def test_a_description_must_be_non_empty_text(description: object) -> None:
    checks = [NotNull("Licence No."), NotNull("Ward", description=description)]  # type: ignore[arg-type]

    with pytest.raises(SuiteDefinitionError) as excinfo:
        Suite("licences", dataset=LICENCES, checks=checks)

    assert str(excinfo.value) == (
        f"checks[1] (not_null:Ward): description must be non-empty text, "
        f"got {description!r}"
    )


def test_a_description_is_kept_as_written() -> None:
    check = NotNull("Ward", description="  every licence is in a ward ")

    suite = Suite("licences", dataset=LICENCES, checks=[check])

    assert suite.checks[0].description == "  every licence is in a ward "
