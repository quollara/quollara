import dataclasses
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, ClassVar

import numpy as np
import pyarrow as pa
import pytest
from support.definitions import (
    BETWEEN_VERSION,
    between_definition,
    not_null_definition,
)

from quollara.core import ir
from quollara.core._declaration import record
from quollara.core.errors import SuiteDefinitionError
from quollara.core.missing import NAN, Missing
from quollara.core.result import Severity
from quollara.core.rule import Outcome, Rule
from quollara.rules import (
    Absent,
    AllOrNone,
    Between,
    ColumnsAscending,
    ColumnsEqual,
    DateFormat,
    InSet,
    LengthBetween,
    Matches,
    NotInSet,
    NotMatches,
    NotNull,
    Satisfies,
    SumEquals,
    Unique,
)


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
            (
                Between("quantity", 1, 100),
                "f612c8d6ce0f5e0b640d2d87234952d29126b453b87ca5cab6479da14fa28db8",
            ),
            (
                NotNull("quantity"),
                "66b2a06ccf19b900d479befcfa2897fd242059857f7d25ec36e8ed8b3a1b0a30",
            ),
            (
                Unique("order_id"),
                "95a9157494c6be74dc6ddb0bdb09e63284287a1c1d0d12a439de17e5856b3261",
            ),
            (
                InSet("status", ["paid", "open"]),
                "253f11efa96c30641f8a436ec8b2689d3b11017a4f2c6633a380102c22f7d110",
            ),
            (
                Matches("code", "^[A-Z]+$"),
                "a72764c54416cfa370d853f840fd4c237729f60185e552133e25e9cd3e7bd343",
            ),
            (
                Satisfies(ir.col("quantity").gt(0)),
                "4e4305f864994b5320d005e0234646c16421530a63618a5b8bf128cd6774f126",
            ),
            (
                NotInSet("status", ["test", "void"]),
                "8e2d212fc9c5d2f78da0a7e361f91eb0dc9a3af1cae90add701bdbf3ae4e61e5",
            ),
            (
                NotMatches("code", "^TEST-"),
                "b263b7b7ab83a9e4c7d550f3df48b2c232adaeb0c39d674c1e851022f7004f75",
            ),
            (
                LengthBetween("sku", 8, 8),
                "9f8e84a28434840c94a9e3537c554309b7d5a9e89d7c7004d7b96a8f66f719f2",
            ),
            (
                Between("quantity", low=0, include_low=False),
                "ba4798afecbb90827ec4c8974e7db9a26f957b662557859c907b7a2880a7bf1f",
            ),
            (
                InSet(["country", "currency"], [("CA", "CAD"), ("US", "USD")]),
                "4da359465cfe8ed527722b14381bc03dc16fd2cc1b367b7844c41d1049778b6f",
            ),
            (
                NotInSet(["lat", "lon"], [(0, 0)]),
                "133cf29bb77db7c42b86d222afd26d31a918dc4f9cee4ce394fce6afaa80d68b",
            ),
            (
                ColumnsAscending(["created_at", "shipped_at"]),
                "95bbddb5b7f155ffc816a4634896619f1a1cabc616aaf212a70c67a7eb6dd943",
            ),
            (
                ColumnsEqual(["billing", "shipping"]),
                "14e27d6815c91281a8e1301b313086c08496826b63eeb3a070a1302c60cd80fe",
            ),
            (
                SumEquals(["subtotal", "tax"], "total"),
                "810382a19bf980ac7ee2f152324064254971f506c27e3509a432117b247aef4f",
            ),
            (
                AllOrNone(["start", "end"]),
                "fe4b6a2a706f36456782a008e625171e9064d9b10c38a539da78ed26e37ac887",
            ),
            (
                Absent("cancel_reason"),
                "4febcfbe580cd2d86dac1fe37f2ef28014096dcefa721a55a060074fe8705c43",
            ),
            (
                DateFormat("order_date", "%d/%m/%Y"),
                "b649c4558b1aaf97eb82b58c443895c0d0f14a5b86b7daeb125014cefa261a18",
            ),
        ],
    )
    def test_pins_built_in_versions(self, rule: Rule, expected: str) -> None:
        assert version(rule) == expected

    def test_records_the_declaration_as_a_reader_writes_it(self) -> None:
        assert record(Between("quantity", 1, 100)).to_dict() == between_definition()
        assert record(NotNull("quantity")).to_dict() == not_null_definition()

    def test_what_is_missing_changes_only_the_versions_of_the_columns_it_names(
        self,
    ) -> None:
        price, isin = NotNull("price"), NotNull("isin")
        marked = Missing([NAN], price=[NAN, -999])

        assert record(price, Missing()).check_version == version(price)
        assert record(price, marked).check_version != version(price)
        assert record(isin, marked).check_version == version(isin)
        assert record(isin, Missing([])).check_version != version(isin)
        assert json.loads(record(price, marked).body)["missing"] == {
            "price": [{"kind": "not_a_number"}, -999]
        }
        assert "missing" not in json.loads(record(price).body)

    def test_what_is_missing_in_a_column_only_where_reads_changes_the_version(
        self,
    ) -> None:
        # A marker there changes which rows the check applies to.
        fine = Absent("fine", where=ir.col("phone").eq("None"))
        marked = Missing([NAN], phone=["None"])
        elsewhere = Missing([NAN], email=["None"])

        assert record(fine, marked).check_version != version(fine)
        assert json.loads(record(fine, marked).body)["missing"] == {"phone": ["None"]}
        assert record(fine, elsewhere).check_version == version(fine)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"name": "renamed"},
            {"description": "New wording"},
            {"mostly": 1.0},
            {"where": None},
            {"severity": Severity.ERROR},
            {"include_low": True, "include_high": True},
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
            {"include_high": False},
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
        pairs = [("CA", "CAD"), ("US", "USD")]
        assert version(InSet(["country", "currency"], pairs)) == version(
            InSet(["country", "currency"], pairs[::-1])
        )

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
        expected = (
            "Missing declares no revision of its own. Add revision: ClassVar[int] = 1"
            if revision is None
            else "Missing's revision must be a whole number from 1 to"
        )
        with pytest.raises(SuiteDefinitionError, match=re.escape(expected)):
            record(Missing())

    @pytest.mark.parametrize(
        ("parameter", "kind"),
        [
            (lambda: 1, "function"),
            (pa.table({"PRIVATE_COLUMN": [1]}), "pyarrow.lib.Table"),
            (np.int64(1), "numpy.int64"),
            (np.float64(1), "numpy.float64"),
            (np.longdouble(1), "numpy.longdouble"),
        ],
    )
    def test_unsupported_fields_are_refused_by_type_without_values(
        self, parameter: Any, kind: str
    ) -> None:
        with pytest.raises(SuiteDefinitionError) as caught:
            record(Probe(parameter))
        assert str(caught.value).startswith(f"parameter is of type {kind}, which")
        assert "PRIVATE" not in str(caught.value)

    def test_cycles_are_refused(self) -> None:
        cycle: list[Any] = []
        cycle.append(cycle)
        with pytest.raises(SuiteDefinitionError, match="contains itself"):
            record(Probe(cycle))

    def test_state_outside_declared_fields_is_refused(self) -> None:
        rule = Probe()
        object.__setattr__(rule, "PRIVATE", "PRIVATE_VALUE")
        with pytest.raises(
            SuiteDefinitionError, match="outside its dataclass fields"
        ) as caught:
            record(rule)
        assert "PRIVATE" not in str(caught.value)

    def test_extra_slots_are_refused(self) -> None:
        @dataclass(frozen=True)
        class Cached(Probe):
            __slots__ = ("cache",)
            revision: ClassVar[int] = 1

        with pytest.raises(SuiteDefinitionError, match="outside its dataclass fields"):
            record(Cached())

    def test_a_slotted_rule_is_recorded(self) -> None:
        @dataclass(frozen=True, slots=True)
        class Slotted(Probe):
            revision: ClassVar[int] = 1
            limit: int = 3

        assert version(Slotted(limit=4)) != version(Slotted())

    def test_pins_effective_defaults_independently_of_omitted_fields(self) -> None:
        # Changing defaults changes semantics even when omitted from the hash.
        # A deliberate change must bump revision and add a new guard entry.
        kinds = (
            Absent,
            AllOrNone,
            Between,
            ColumnsAscending,
            ColumnsEqual,
            DateFormat,
            InSet,
            LengthBetween,
            Matches,
            NotInSet,
            NotMatches,
            NotNull,
            Satisfies,
            SumEquals,
            Unique,
        )
        for kind in kinds:
            defaults = {
                f.name: f.default
                for f in dataclasses.fields(kind)
                if f.default is not dataclasses.MISSING
            }
            expected: dict[str, object] = {
                "name": None,
                "description": None,
                "where": None,
                "severity": Severity.ERROR,
                "mostly": 1.0,
            }
            if kind is Between:
                # Both ends included is the meaning Between always had.
                expected.update(
                    low=None, high=None, include_low=True, include_high=True
                )
            if kind is LengthBetween:
                expected.update(low=None, high=None)
            if kind is ColumnsAscending:
                expected.update(strict=False)
            if kind is SumEquals:
                expected.update(within=None)
            if kind is DateFormat:
                expected["format"] = "%Y-%m-%d"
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
