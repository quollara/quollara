import dataclasses
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Any, ClassVar

import pytest

from quollara.core import ir
from quollara.core.result import Severity
from quollara.core.rule import Outcome, Requirement, Rule, Unit, columns_read
from quollara.rules import (
    Between,
    InSet,
    Matches,
    NotNull,
    Satisfies,
    SumEquals,
    Unique,
)


@dataclass(frozen=True)
class NoNulls(Rule):
    """A column has no null values."""

    rule_type: ClassVar[str] = "no_nulls"
    revision: ClassVar[int] = 1
    column: str

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"nulls": ir.count_where(ir.col(self.column).is_null())}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        nulls = values["nulls"]
        return Outcome.within(
            nulls, maximum=0, unit=Unit.COUNT, failing=nulls, skipped=0
        )

    def describe(self) -> str:
        return f"{self.column} has no null values"


@dataclass(frozen=True)
class BothPresent(Rule):
    """Two columns are never null together."""

    rule_type: ClassVar[str] = "both_present"
    revision: ClassVar[int] = 1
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
class AlwaysPass(Rule):
    """A rule without metrics, for column-free identity and default behavior."""

    rule_type: ClassVar[str] = "always_pass"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.passed_if(True)

    def describe(self) -> str:
        return "always passes"


class TestOutcome:
    @pytest.mark.parametrize(
        ("observed", "passed"),
        [
            (61800666026.485, True),
            (61800666026.495, True),
            (61800666026.48499, False),
            (61800666026.49501, False),
            (None, False),
            (math.nan, False),
        ],
    )
    def test_near_uses_inclusive_decimal_text_bounds(
        self, observed: float | None, passed: bool
    ) -> None:
        outcome = Outcome.near(observed, 61800666026.49, within=0.005)

        assert outcome.required == Requirement(
            float("61800666026.485"), float("61800666026.495")
        )
        assert outcome.passed is passed

    def test_near_carries_outcome_details(self) -> None:
        assert Outcome.near(
            10,
            10,
            within=0,
            unit=Unit.COUNT,
            failing=0,
            skipped=1,
            missing_columns=["total"],
            message="orders",
        ) == Outcome(
            passed=True,
            observed=10,
            unit=Unit.COUNT,
            required=Requirement(10, 10),
            failing=0,
            skipped=1,
            missing_columns=("total",),
            message="orders",
        )

    def test_near_preserves_large_integer_ends(self) -> None:
        target = 10**40
        outcome = Outcome.near(target, target, within=1)

        assert outcome.required == Requirement(target - 1, target + 1)
        assert outcome.required is not None
        assert isinstance(outcome.required.minimum, int)

    def test_near_decimal_ends_ignore_the_ambient_precision(self) -> None:
        with localcontext() as context:
            context.prec = 4
            outcome = Outcome.near(
                Decimal("1234567890123456789012345678.125"),
                Decimal("1234567890123456789012345678.12"),
                within=Decimal("0.005"),
            )

        assert outcome.passed
        assert outcome.required == Requirement(
            Decimal("1234567890123456789012345678.115"),
            Decimal("1234567890123456789012345678.125"),
        )

    @pytest.mark.parametrize(
        ("target", "within", "expected"),
        [
            (1, 0.1, Requirement(0.9, 1.1)),
            (1.0, 1, Requirement(0.0, 2.0)),
            (Decimal("1"), 0.1, Requirement(Decimal("0.9"), Decimal("1.1"))),
            (1.0, Decimal("0.1"), Requirement(0.9, 1.1)),
        ],
    )
    def test_near_accepts_mixed_numeric_types(
        self,
        target: int | float | Decimal,
        within: int | float | Decimal,
        expected: Requirement,
    ) -> None:
        assert Outcome.near(target, target, within=within).required == expected

    def test_near_zero_decimal_tolerance_keeps_a_float_target(self) -> None:
        outcome = Outcome.near(0.1, 0.1, within=Decimal("0"))

        assert outcome.passed
        assert outcome.required is not None
        assert type(outcome.required.minimum) is float
        assert outcome.required == Requirement(0.1, 0.1)

    def test_near_float_bounds_beyond_the_range_become_infinite(self) -> None:
        outcome = Outcome.near(math.inf, 1e308, within=1e308)

        assert outcome.required == Requirement(0.0, math.inf)
        assert outcome.passed

    @pytest.mark.parametrize("name", ["target", "within"])
    @pytest.mark.parametrize("value", [True, False, "1", None, 1j])
    def test_near_rejects_non_numbers(self, name: str, value: Any) -> None:
        arguments = {"target": 1, "within": 0, name: value}
        with pytest.raises(TypeError, match=name):
            Outcome.near(1, **arguments)

    @pytest.mark.parametrize("name", ["target", "within"])
    @pytest.mark.parametrize(
        "value",
        [
            math.nan,
            math.inf,
            -math.inf,
            Decimal("NaN"),
            Decimal("sNaN"),
            Decimal("Infinity"),
        ],
    )
    def test_near_rejects_non_finite_numbers(self, name: str, value: Any) -> None:
        arguments = {"target": 1, "within": 0, name: value}
        with pytest.raises(ValueError, match=f"{name} must be finite"):
            Outcome.near(1, **arguments)

    @pytest.mark.parametrize("value", [-1, -0.1, Decimal("-0.01")])
    def test_near_rejects_negative_tolerances(
        self, value: int | float | Decimal
    ) -> None:
        with pytest.raises(ValueError, match="within must be non-negative"):
            Outcome.near(1, 1, within=value)

    @pytest.mark.parametrize("condition", [True, False])
    def test_passed_if_carries_condition_and_details(self, condition: bool) -> None:
        outcome = Outcome.passed_if(
            condition,
            observed=0.97,
            unit=Unit.SHARE,
            failing=12,
            skipped=0,
            message="m",
        )

        assert outcome == Outcome(
            passed=condition,
            observed=0.97,
            unit=Unit.SHARE,
            failing=12,
            skipped=0,
            message="m",
        )

    @pytest.mark.parametrize(
        ("failing", "skipped"), [(3, None), (None, 0)], ids=["failing", "skipped"]
    )
    def test_failing_and_skipped_come_together(
        self, failing: int | None, skipped: int | None
    ) -> None:
        # A run counts the passing rows from both.
        with pytest.raises(ValueError, match="given together"):
            Outcome(passed=False, failing=failing, skipped=skipped)

    @pytest.mark.parametrize("failing", [-1, True, 1.5])
    def test_failing_is_a_number_of_rows(self, failing: object) -> None:
        with pytest.raises(ValueError, match="failing must be a non-negative integer"):
            Outcome(passed=False, failing=failing, skipped=0)  # type: ignore[arg-type]

    def test_a_vacuous_pass_over_rows_fails_none(self) -> None:
        assert Outcome.vacuous_pass(skipped=0).failing == 0
        assert Outcome.vacuous_pass().failing is None

    def test_vacuous_pass_passes_without_observation(self) -> None:
        outcome = Outcome.vacuous_pass()

        assert outcome.passed
        assert outcome.observed is None
        assert outcome.message == "no values to check"

    def test_an_outcome_skips_nothing_unless_it_says_so(self) -> None:
        outcome = Outcome.within(0.5, minimum=1, unit=Unit.SHARE)

        assert (outcome.skipped, outcome.missing_columns) == (None, ())

    @pytest.mark.parametrize(
        "build",
        [
            lambda: Outcome.within(
                0.5, minimum=1, failing=0, skipped=2, missing_columns=["quantity"]
            ),
            lambda: Outcome.passed_if(
                True, failing=0, skipped=2, missing_columns=["quantity"]
            ),
            lambda: Outcome.vacuous_pass(skipped=2, missing_columns=["quantity"]),
        ],
        ids=["within", "passed_if", "vacuous_pass"],
    )
    def test_skipped_rows_are_recorded_with_their_missing_columns(
        self,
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
        self,
        skipped: int,
        missing_columns: object,
        error: type[Exception],
        message: str,
    ) -> None:
        with pytest.raises(error) as excinfo:
            Outcome(
                passed=True,
                failing=0,
                skipped=skipped,
                missing_columns=missing_columns,  # type: ignore[arg-type]
            )

        assert str(excinfo.value) == message

    @pytest.mark.parametrize(
        ("observed", "passed"),
        [(0.98, True), (1.0, True), (0.9799, False), (None, False)],
    )
    def test_within_passes_from_the_minimum_up(
        self, observed: float | None, passed: bool
    ) -> None:
        outcome = Outcome.within(
            observed, minimum=0.98, unit=Unit.SHARE, failing=2, skipped=0
        )

        assert outcome == Outcome(
            passed=passed,
            observed=observed,
            unit=Unit.SHARE,
            required=Requirement(minimum=0.98),
            failing=2,
            skipped=0,
        )

    @pytest.mark.parametrize(
        ("observed", "passed"), [(9, False), (10, True), (20, True), (21, False)]
    )
    def test_within_includes_both_ends(self, observed: int, passed: bool) -> None:
        outcome = Outcome.within(observed, minimum=10, maximum=20, unit=Unit.COUNT)

        assert outcome.passed is passed

    def test_within_needs_an_end(self) -> None:
        with pytest.raises(ValueError, match="needs a minimum, a maximum, or both"):
            Outcome.within(5)

    def test_within_raises_for_a_value_it_cannot_compare(self) -> None:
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
    def test_values_must_fit_their_unit(self, unit: Unit, value: object) -> None:
        with pytest.raises(ValueError, match=f"is not a {unit.value}"):
            Outcome.passed_if(True, observed=value, unit=unit)  # type: ignore[arg-type]

    def test_the_ends_of_a_range_must_fit_the_unit_too(self) -> None:
        with pytest.raises(ValueError, match=r"1\.5 is not a share"):
            Outcome.within(0.5, maximum=1.5, unit=Unit.SHARE)

    def test_an_outcome_cannot_contradict_its_range(self) -> None:
        with pytest.raises(
            ValueError,
            match=r"passed is True, but the observed value 0\.5 is outside the "
            r"required",
        ):
            Outcome(passed=True, observed=0.5, required=Requirement(minimum=0.85))


class TestRule:
    @pytest.mark.parametrize(
        ("rule", "check_id"),
        [
            (NoNulls("Licence No."), "no_nulls:Licence No."),
            (BothPresent("b", "a"), "both_present:b,a"),
            (AlwaysPass(), "always_pass"),
            (
                NoNulls("Licence No.", name="licence_number_present"),
                "licence_number_present",
            ),
        ],
    )
    def test_check_id_uses_name_or_rule_type_and_columns(
        self, rule: Rule, check_id: str
    ) -> None:
        assert rule.check_id == check_id

    def test_referenced_columns_come_from_metrics(self) -> None:
        assert BothPresent("b", "a").referenced_columns == ("b", "a")
        assert AlwaysPass().referenced_columns == ()

    def test_severity_defaults_to_error(self) -> None:
        assert NoNulls("a").severity is Severity.ERROR
        assert NoNulls("a", severity=Severity.WARN).severity is Severity.WARN

    def test_base_fields_are_keyword_only(self) -> None:
        with pytest.raises(TypeError):
            NoNulls("a", "my_name")  # type: ignore[call-arg]

    def test_rules_are_immutable_values(self) -> None:
        rule = NoNulls("a")

        with pytest.raises(dataclasses.FrozenInstanceError):
            rule.column = "b"  # type: ignore[misc]
        assert rule == NoNulls("a")
        assert hash(rule) == hash(NoNulls("a"))

    def test_without_all_abstract_methods_cannot_be_instantiated(self) -> None:
        @dataclass(frozen=True)
        class Incomplete(Rule):
            def metrics(self) -> Mapping[str, ir.Agg]:
                return {}

        with pytest.raises(TypeError, match="abstract"):
            Incomplete()  # type: ignore[abstract]

    def test_evaluate_decides_from_metric_values(self) -> None:
        rule = NoNulls("a")

        assert rule.evaluate({"nulls": 0}) == Outcome(
            passed=True,
            observed=0,
            unit=Unit.COUNT,
            required=Requirement(maximum=0),
            failing=0,
            skipped=0,
        )
        assert not rule.evaluate({"nulls": 3}).passed

    def test_without_rule_type_cannot_be_instantiated(self) -> None:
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

    def test_intermediate_base_may_leave_rule_type_to_subclasses(self) -> None:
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
            revision: ClassVar[int] = 1

        assert Present("a").check_id == "present:a"

    def test_rules_have_no_row_level_condition_by_default(self) -> None:
        assert AlwaysPass().failing_rows() is None

    def test_a_rule_has_no_description_unless_given(self) -> None:
        assert NoNulls("a").description is None

    def test_custom_rule_can_extend_its_parents_description_with_one_scope(
        self,
    ) -> None:
        class Required(NoNulls):
            def describe(self) -> str:
                return f"required: {super().describe()}"

        scoped = Required("quantity", where=ir.col("status").eq("paid"))

        assert (
            scoped.describe()
            == "For rows where status is 'paid', required: quantity has no null values"
        )

    def test_inherited_class_description_uses_the_concrete_rule(self) -> None:
        class Named(NoNulls):
            @classmethod
            def describe(cls) -> str:
                return cls.__name__

        class Required(Named):
            pass

        rule = Required("quantity", where=ir.col("status").eq("paid"))

        assert Required.describe() == "Required"
        assert rule.describe() == "For rows where status is 'paid', Required"

    @pytest.mark.parametrize(
        "rule",
        [
            NotNull("a", description="every order has an ID"),
            Unique("a", description="every order has an ID"),
            Matches("a", "^[A-Z]+$", description="every order has an ID"),
            InSet("a", ["x"], description="every order has an ID"),
            Between("a", 1, 9, description="every order has an ID"),
            Satisfies(ir.col("a").gt(0), description="every order has an ID"),
        ],
        ids=lambda rule: rule.rule_type,
    )
    def test_every_built_in_rule_takes_a_description(self, rule: Rule) -> None:
        undescribed = dataclasses.replace(rule, description=None)

        assert rule.description == "every order has an ID"
        assert rule.check_id == undescribed.check_id
        assert rule.describe() == undescribed.describe()

    def test_a_rule_applies_to_every_row_unless_given_where(self) -> None:
        assert NotNull("order_id").where is None

    @pytest.mark.parametrize(
        "rule",
        [
            NotNull("a", where=ir.col("b").eq(1)),
            Unique("a", where=ir.col("b").eq(1)),
            Matches("a", "^x$", where=ir.col("b").eq(1)),
            InSet("a", ["x"], where=ir.col("b").eq(1)),
            Between("a", 1, 2, where=ir.col("b").eq(1)),
            Satisfies(ir.col("a").gt(0), where=ir.col("b").eq(1)),
        ],
        ids=lambda rule: rule.rule_type,
    )
    def test_every_built_in_rule_takes_where(self, rule: Rule) -> None:
        assert rule.where == ir.col("b").eq(1)

    def test_where_is_keyword_only_part_of_the_value_and_not_of_the_id(self) -> None:
        paid = ir.col("status").eq("paid")

        assert NotNull("amount", where=paid) == NotNull("amount", where=paid)
        assert NotNull("amount", where=paid) != NotNull("amount")
        assert NotNull("amount", where=paid).check_id == "not_null:amount"
        with pytest.raises(TypeError):
            NotNull("amount", 1.0, None, Severity.ERROR, None, paid)  # type: ignore[call-arg]

    def test_the_description_is_keyword_only(self) -> None:
        with pytest.raises(TypeError):
            NotNull("a", 1.0, "every order has an ID")  # type: ignore[call-arg]


class TestColumnsRead:
    def test_lists_measured_columns_then_those_only_where_reads(self) -> None:
        check = NotNull("fine", where=ir.col("phone").eq("None") & ir.col("fine").ne(0))

        assert columns_read(check) == ("fine", "phone")

    def test_a_check_without_where_reads_what_it_measures(self) -> None:
        assert columns_read(SumEquals(["g", "h"], "i")) == ("g", "h", "i")
