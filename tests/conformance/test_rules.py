import dataclasses
import math

import pyarrow as pa
from hypothesis import given
from hypothesis import strategies as st
from support.runtime import holdable

import quollara as qa
from quollara.core import ir
from quollara.core.planning import plan_checks
from quollara.core.rule import Rule
from quollara.core.runtime import Runtime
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

from .strategies import COLUMNS, GROUPS, PATTERNS, STRING_COLUMNS, tables

type RowRule = (
    Absent
    | AllOrNone
    | ColumnsAscending
    | ColumnsEqual
    | DateFormat
    | SumEquals
    | NotNull
    | Unique
    | Matches
    | NotMatches
    | LengthBetween
    | InSet
    | NotInSet
    | Between
)


_mostly = st.sampled_from([1.0, 0.5, 0.0]) | st.floats(0, 1)


@st.composite
def row_rules(draw: st.DrawFn) -> RowRule:
    """A built-in row-level rule on columns its types suit."""
    mostly = draw(_mostly)
    kind = draw(
        st.sampled_from(
            [
                "not_null",
                "unique",
                "matches",
                "not_matches",
                "length_between",
                "date_format",
                "in_set",
                "not_in_set",
                "between",
            ]
        )
    )
    if kind == "not_null":
        return NotNull(
            draw(st.sampled_from(list(COLUMNS))),
            mostly=mostly,
            nan_is_missing=draw(st.booleans()),
        )
    if kind == "unique":
        names = draw(
            st.lists(
                st.sampled_from(list(COLUMNS)), min_size=1, max_size=2, unique=True
            )
        )
        return Unique(names, mostly=mostly)
    if kind in ("matches", "not_matches", "length_between", "date_format"):
        column = draw(st.sampled_from([*STRING_COLUMNS, "untyped"]))
        if kind == "date_format":
            formats = st.sampled_from(["%Y-%m-%d", "%d/%m/%Y", "%Y%m%d", "%Y-%m"])
            return DateFormat(column, draw(formats), mostly=mostly)
        if kind == "length_between":
            low, high = sorted(
                draw(st.lists(st.integers(0, 3), min_size=2, max_size=2))
            )
            sides = draw(st.sampled_from(["both", "low", "high"]))
            return LengthBetween(
                column,
                low=None if sides == "high" else low,
                high=None if sides == "low" else high,
                mostly=mostly,
            )
        rule = Matches if kind == "matches" else NotMatches
        return rule(column, draw(st.sampled_from(PATTERNS)), mostly=mostly)
    columns, literals = draw(st.sampled_from(GROUPS))
    column = draw(st.sampled_from([*columns, "untyped"]))
    if kind in ("in_set", "not_in_set"):
        values = draw(st.lists(literals, min_size=1, max_size=3))
        return (InSet if kind == "in_set" else NotInSet)(column, values, mostly=mostly)
    low, high = sorted(draw(st.lists(literals, min_size=2, max_size=2)))
    sides = draw(st.sampled_from(["both", "low", "high"]))
    # An end left out of equal bounds admits nothing, which Between refuses.
    open_ends = low != high or sides != "both"
    return Between(
        column,
        low=None if sides == "high" else low,
        high=None if sides == "low" else high,
        mostly=mostly,
        include_low=sides == "high" or not open_ends or draw(st.booleans()),
        include_high=sides == "low" or not open_ends or draw(st.booleans()),
    )


# Groups of columns whose values add up with each other.
_ADDABLE = [
    (["int", "untyped"], st.integers(-3, 3), False),
    (
        ["decimal", "untyped"],
        _decimals := st.decimals("-9.99", "9.99", places=2),
        False,
    ),
    (["float", "float32", "untyped"], st.floats(-1e3, 1e3, allow_nan=False), True),
]


@st.composite
def column_rules(draw: st.DrawFn) -> RowRule:
    """A built-in rule across columns, or on whether a value is present."""
    mostly = draw(_mostly)
    kind = draw(
        st.sampled_from(
            ["ascending", "equal", "sum", "all_or_none", "absent", "combination"]
        )
    )
    if kind in ("ascending", "equal"):
        columns, _ = draw(st.sampled_from(GROUPS))
        names = draw(
            st.lists(
                st.sampled_from([*columns, "untyped"]),
                min_size=2,
                max_size=3,
                unique=True,
            )
        )
        if kind == "equal":
            return ColumnsEqual(names, mostly=mostly)
        return ColumnsAscending(names, strict=draw(st.booleans()), mostly=mostly)
    if kind == "sum":
        candidates, literals, floats = draw(st.sampled_from(_ADDABLE))
        names = draw(
            st.lists(st.sampled_from(candidates), min_size=2, max_size=3, unique=True)
        )
        if len(names) == 3 and draw(st.booleans()):
            *names, total = names
        else:
            total = draw(literals)
        within = draw(st.none() | st.sampled_from([0, 0.5])) if floats else None
        return SumEquals(names, total, within=within, mostly=mostly)
    if kind == "all_or_none":
        names = draw(
            st.lists(
                st.sampled_from(list(COLUMNS)), min_size=2, max_size=3, unique=True
            )
        )
        return AllOrNone(names, mostly=mostly)
    if kind == "absent":
        return Absent(
            draw(st.sampled_from(list(COLUMNS))),
            mostly=mostly,
            nan_is_missing=draw(st.booleans()),
        )
    (first, first_values), (second, second_values) = draw(
        st.lists(st.sampled_from(GROUPS), min_size=2, max_size=2)
    )
    names = [draw(st.sampled_from(first)), draw(st.sampled_from(second))]
    if names[0] == names[1]:
        names = [names[0], "untyped"]
    combinations = draw(
        st.lists(st.tuples(first_values, second_values), min_size=1, max_size=3)
    )
    rule = InSet if draw(st.booleans()) else NotInSet
    return rule(names, combinations, mostly=mostly)


_any_rules = st.lists(row_rules() | column_rules(), min_size=1, max_size=3)


class TestBuiltInRules:
    def test_price_completeness_counts_and_exports_the_selected_missing_prices(
        self, runtime: Runtime
    ) -> None:
        prices = [None, math.nan, math.nan, 0.0, math.inf, -math.inf] + [12.5] * 994
        table = pa.table({"id": range(1000), "price": prices})
        strict_null = NotNull("price", mostly=0.995, name="null_only")
        valid_price = NotNull("price", mostly=0.995, nan_is_missing=True)
        failures = qa.FailingRows()
        suite = qa.Suite(
            "prices",
            dataset=qa.sources.InMemory(table),
            checks=[strict_null, valid_price],
        )
        result = qa.run(suite, runtime=runtime, failing_rows=failures)

        for rule, ids, share in (
            (strict_null, [0], 0.999),
            (valid_price, [0, 1, 2], 0.997),
        ):
            check = result.check(rule)
            assert check.status is qa.Status.PASSED
            assert (check.failing, check.skipped, check.invalid, check.observed) == (
                len(ids),
                0,
                0,
                share,
            )
            assert failures.for_check(rule).column("id").to_pylist() == ids
            assert qa.testing.evaluate(rule, table).failing == tuple(ids)

    @given(table=tables(), rules=_any_rules)
    def test_rules_capture_their_failing_rows_and_pass_by_mostly(
        self, runtime: Runtime, table: pa.Table, rules: list[RowRule]
    ) -> None:
        checks = [
            dataclasses.replace(rule, name=f"check_{i}") for i, rule in enumerate(rules)
        ]
        table = holdable(runtime, table, plan_checks(checks, failing_rows=True))
        failures = qa.FailingRows()
        suite = qa.Suite("contract", dataset=qa.sources.InMemory(table), checks=checks)

        result = qa.run(suite, runtime=runtime, failing_rows=failures)

        for rule, check in zip(checks, result.checks, strict=True):
            assert check.error is None, (rule, check.error)
            assert failures.for_check(rule).num_rows == (check.failing or 0), rule
            if check.observed is None:
                assert check.status is qa.Status.PASSED, rule
            else:
                assert isinstance(check.observed, float)
                passed = check.status is qa.Status.PASSED
                assert passed == (check.observed >= rule.mostly), rule

    @given(table=tables(), rules=_any_rules)
    def test_every_row_is_in_one_count_as_the_reference_judges_it(
        self, runtime: Runtime, table: pa.Table, rules: list[RowRule]
    ) -> None:
        checks = [
            dataclasses.replace(rule, name=f"check_{i}") for i, rule in enumerate(rules)
        ]
        table = holdable(runtime, table, plan_checks(checks, failing_rows=False))
        suite = qa.Suite("contract", dataset=qa.sources.InMemory(table), checks=checks)

        result = qa.run(suite, runtime=runtime)

        for rule, check in zip(checks, result.checks, strict=True):
            verdicts = qa.testing.evaluate(rule, table).verdicts
            judged = [verdict for verdict in verdicts if verdict != "out of scope"]
            expected = (
                len(judged),
                judged.count("passes"),
                judged.count("fails"),
                sum(verdict.startswith("skipped") for verdict in judged),
            )
            counted = (check.applies_to, check.passing, check.failing, check.skipped)
            assert counted == expected, rule


_EXTREMES = st.sampled_from([-(2**63), -1, 0, 1, 2**63 - 1]) | st.none()


@st.composite
def overflowing(draw: st.DrawFn) -> pa.Table:
    """Small Int64 tables whose sums often leave Int64."""
    size = draw(st.integers(0, 6))
    a = draw(st.lists(_EXTREMES, min_size=size, max_size=size))
    b = draw(st.lists(_EXTREMES, min_size=size, max_size=size))
    return pa.table({"a": pa.array(a, pa.int64()), "b": pa.array(b, pa.int64())})


@st.composite
def failable_rules(draw: st.DrawFn) -> Rule:
    """A rule whose condition, or whose where=, can fail on a row."""
    total = ir.col("a").add(ir.col("b"))
    mostly = draw(_mostly)
    match draw(st.sampled_from(["satisfies", "either", "scoped", "both"])):
        case "satisfies":
            return Satisfies(total.gt(0), mostly=mostly)
        case "either":
            # A failure is never decided from the other side of |.
            return Satisfies(total.gt(0) | ir.col("b").is_null(), mostly=mostly)
        case "scoped":
            return NotNull("b", where=total.ge(0), mostly=mostly)
        case _:
            return Satisfies(total.lt(0), where=ir.col("a").add(1).gt(0))


class TestInvalidRows:
    @given(
        table=overflowing(), rules=st.lists(failable_rules(), min_size=1, max_size=3)
    )
    def test_every_row_is_in_one_of_four_counts_as_the_reference_judges_it(
        self, runtime: Runtime, table: pa.Table, rules: list[Rule]
    ) -> None:
        checks = [
            dataclasses.replace(rule, name=f"check_{i}") for i, rule in enumerate(rules)
        ]
        table = holdable(runtime, table, plan_checks(checks, failing_rows=True))
        failures = qa.FailingRows()
        suite = qa.Suite("contract", dataset=qa.sources.InMemory(table), checks=checks)

        result = qa.run(suite, runtime=runtime, failing_rows=failures)

        assert result.error is None, result.error
        for rule, check in zip(checks, result.checks, strict=True):
            assert check.error is None, (rule, check.error)
            tried = qa.testing.evaluate(rule, table)
            judged = [
                verdict for verdict in tried.verdicts if verdict != "out of scope"
            ]
            expected = (
                len(judged),
                judged.count("passes"),
                judged.count("fails"),
                sum(verdict.startswith("skipped") for verdict in judged),
                sum(verdict.startswith("invalid") for verdict in judged),
            )
            counted = (
                check.applies_to,
                check.passing,
                check.failing,
                check.skipped,
                check.invalid,
            )
            assert counted == expected, rule
            assert check.status.is_passing == tried.passed, rule
            invalid_rows = failures.invalid(rule).to_pylist()
            assert invalid_rows == [
                table.slice(i, 1).to_pylist()[0] for i in tried.invalid
            ]
