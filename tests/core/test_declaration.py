import dataclasses
import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, ClassVar

import numpy as np
import pyarrow as pa
import pytest
from support.definitions import BETWEEN_VERSION, between_definition

from quollara.core import ir
from quollara.core._declaration import record
from quollara.core.errors import SuiteDefinitionError
from quollara.core.result import Severity
from quollara.core.rule import Outcome, Rule
from quollara.rules import Between, InSet, Matches, NotNull, Satisfies, Unique


@dataclass(frozen=True)
class Probe(Rule):
    rule_type: ClassVar[str] = "probe"
    revision: ClassVar[int] = 1
    parameter: Any = None

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.within(values["rows"], minimum=1)

    def describe(self) -> str:
        return "at least one row"


def version(rule: Rule) -> str:
    return record(rule).check_version


class TestRecord:
    @pytest.mark.parametrize(
        ("rule", "expected"),
        [
            (Between("quantity", 1, 100), BETWEEN_VERSION),
            (
                NotNull("quantity"),
                "1883a5fd38a27bc57a4cc7d950d6eaff2bd72eaec1b0a674b711e8dcef3594a8",
            ),
            (
                Unique("order_id"),
                "b8ec958c7b1cefadec954b1ef65fea0f2525286ddd81afee7c9ea804db3e41c5",
            ),
            (
                InSet("status", ["paid", "open"]),
                "2590a51ff2dd550d39aa4186a6aa93001f509dafe06955c51be2e9d5a35b96d7",
            ),
            (
                Matches("code", "^[A-Z]+$"),
                "139f4d2d240b857afd226f54e0a25f7edc541ecc1f908e6529bc3e7972693af8",
            ),
            (
                Satisfies(ir.col("quantity").gt(0)),
                "431c98648d9a4d8d1e8fdcd5faac993e4491e2f1962d8ec2dcab93646f80052a",
            ),
        ],
    )
    def test_pins_built_in_versions(self, rule: Rule, expected: str) -> None:
        assert version(rule) == expected

    def test_records_the_declared_fields_and_computation(self) -> None:
        captured = record(Between("quantity", 1, 100))
        assert captured.to_dict() == between_definition()

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"name": "renamed"},
            {"description": "New wording"},
            {"mostly": 1.0},
            {"where": None},
            {"severity": Severity.ERROR},
        ],
    )
    def test_presentation_and_explicit_defaults_preserve_versions(
        self, kwargs: dict[str, Any]
    ) -> None:
        assert version(Between("quantity", 1, 100, **kwargs)) == BETWEEN_VERSION

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"high": 200},
            {"mostly": 0.9},
            {"mostly": 1},
            {"severity": Severity.WARN},
            {"where": ir.col("paid").eq(True)},
            {"high": 100.0},
            {"high": Decimal("100")},
        ],
    )
    def test_meaning_and_scalar_type_changes_get_new_versions(
        self, kwargs: dict[str, Any]
    ) -> None:
        assert (
            version(replace(Between("quantity", 1, 100), **kwargs)) != BETWEEN_VERSION
        )

    def test_set_membership_is_order_independent_without_mutating_the_rule(
        self,
    ) -> None:
        original = InSet("status", ["paid", "open"])
        other = InSet("status", ["open", "paid"])
        assert version(original) == version(other)
        assert original.values == ("paid", "open")
        assert version(Satisfies(ir.col("status").is_in(["paid", "open"]))) == version(
            Satisfies(ir.col("status").is_in(["open", "paid"]))
        )
        assert version(InSet("x", [1, 2])) != version(InSet("x", [1, 1, 2]))

    def test_new_neutral_fields_do_not_change_the_version(self) -> None:
        @dataclass(frozen=True)
        class Extended(Probe):
            revision: ClassVar[int] = 1
            unused: bool = False
            unused_list: list[Any] = field(default_factory=list)

        assert version(Probe()) == version(Extended())
        assert version(Probe()) != version(Extended(unused=True))

    def test_does_not_call_arbitrary_default_factories(self) -> None:
        calls = []

        def factory() -> str:
            calls.append(1)
            return "value"

        @dataclass(frozen=True)
        class Extended(Probe):
            revision: ClassVar[int] = 1
            extra: str = field(default_factory=factory)

        rule = Extended()
        assert calls == [1]
        version(rule)
        assert calls == [1]

    def test_a_changed_default_needs_a_revision_to_avoid_false_equivalence(
        self,
    ) -> None:
        @dataclass(frozen=True)
        class Original(Probe):
            revision: ClassVar[int] = 1
            parameter: Any = 1

            def evaluate(self, values: Mapping[str, Any]) -> Outcome:
                return Outcome.within(values["rows"], minimum=self.parameter)

        @dataclass(frozen=True)
        class ChangedDefault(Original):
            revision: ClassVar[int] = 1
            parameter: Any = 2

        class Revised(ChangedDefault):
            revision: ClassVar[int] = 2

        assert Original().evaluate({"rows": 1}).passed
        assert not ChangedDefault().evaluate({"rows": 1}).passed
        assert version(Original()) == version(ChangedDefault())
        assert version(Original()) != version(Revised())

    def test_revisions_cover_decision_changes(self) -> None:
        @dataclass(frozen=True)
        class Revised(Probe):
            revision: ClassVar[int] = 2

        assert version(Probe()) != version(Revised())

    def test_computation_and_evidence_are_both_included(self) -> None:
        class Metrics(Probe):
            revision: ClassVar[int] = 1

            def metrics(self) -> Mapping[str, ir.Agg]:
                return {"rows": ir.count(ir.col("x"))}

        class Evidence(Probe):
            revision: ClassVar[int] = 1

            def failing_rows(self) -> ir.Expr:
                return ir.col("x").is_null()

        assert len({version(Probe()), version(Metrics()), version(Evidence())}) == 3

    @pytest.mark.parametrize("revision", [None, True, 1.0, 0, -1, 2**63, "1"])
    def test_concrete_classes_must_declare_a_valid_revision(
        self, revision: Any
    ) -> None:
        class Missing(Probe):
            pass

        if revision is not None:
            Missing.revision = revision
        with pytest.raises(SuiteDefinitionError, match="revision"):
            record(Missing())

    @pytest.mark.parametrize(
        "parameter",
        [
            lambda: 1,
            pa.table({"PRIVATE_COLUMN": [1]}),
            np.int64(1),
            np.float64(1),
            np.longdouble(1),
        ],
    )
    def test_unsupported_fields_are_refused_without_values(
        self, parameter: Any
    ) -> None:
        with pytest.raises(SuiteDefinitionError, match=r"fields\.parameter") as caught:
            record(Probe(parameter))
        assert "PRIVATE" not in str(caught.value)

    def test_cycles_are_refused(self) -> None:
        cycle: list[Any] = []
        cycle.append(cycle)
        with pytest.raises(SuiteDefinitionError, match="cyclic"):
            record(Probe(cycle))

    @pytest.mark.parametrize("flag", [False, True])
    def test_removed_versioning_flag_is_refused(self, flag: bool) -> None:
        class Legacy(Probe):
            revision: ClassVar[int] = 1
            versioned: ClassVar[bool] = flag

        with pytest.raises(SuiteDefinitionError, match="remove this flag"):
            record(Legacy())

    def test_state_outside_declared_fields_is_refused(self) -> None:
        rule = Probe()
        object.__setattr__(rule, "PRIVATE", "PRIVATE_VALUE")
        with pytest.raises(
            SuiteDefinitionError, match="outside dataclass fields"
        ) as caught:
            record(rule)
        assert "PRIVATE" not in str(caught.value)

    def test_pins_effective_defaults_independently_of_omitted_fields(self) -> None:
        # Changing defaults changes semantics even when omitted from the hash.
        # A deliberate change must bump revision and add a new guard entry.
        for kind in (Between, InSet, Matches, NotNull, Satisfies, Unique):
            defaults = {
                f.name: f.default
                for f in dataclasses.fields(kind)
                if f.default is not dataclasses.MISSING
            }
            expected = {
                "name": None,
                "description": None,
                "where": None,
                "severity": Severity.ERROR,
                "mostly": 1.0,
            }
            if kind is Between:
                expected.update(low=None, high=None)
            assert defaults == {1: expected}[kind.revision]
            assert type(defaults["mostly"]) is float

    @pytest.mark.parametrize("seed", ["1", "42", "random"])
    def test_agrees_across_fresh_processes(self, seed: str) -> None:
        code = (
            "from quollara.core._declaration import record; "
            "from quollara.rules import Between; "
            "print(record(Between('quantity',1,100)).check_version)"
        )
        output = subprocess.check_output(
            [sys.executable, "-c", code],
            env={**os.environ, "PYTHONHASHSEED": seed},
            text=True,
        )
        assert output.strip() == BETWEEN_VERSION
