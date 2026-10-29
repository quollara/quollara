import dataclasses

import pyarrow as pa
from hypothesis import given
from hypothesis import strategies as st
from support.runtime import holdable

import quollara as qa
from quollara.core.planning import plan_checks
from quollara.core.runtime import Runtime
from quollara.rules import Between, InSet, Matches, NotNull, Unique

from .strategies import COLUMNS, GROUPS, PATTERNS, STRING_COLUMNS, tables

type RowRule = NotNull | Unique | Matches | InSet | Between


_mostly = st.sampled_from([1.0, 0.5, 0.0]) | st.floats(0, 1)


@st.composite
def row_rules(draw: st.DrawFn) -> RowRule:
    """A built-in row-level rule on columns its types suit."""
    mostly = draw(_mostly)
    kind = draw(st.sampled_from(["not_null", "unique", "matches", "in_set", "between"]))
    if kind == "not_null":
        return NotNull(draw(st.sampled_from(list(COLUMNS))), mostly=mostly)
    if kind == "unique":
        names = draw(
            st.lists(
                st.sampled_from(list(COLUMNS)), min_size=1, max_size=2, unique=True
            )
        )
        return Unique(names, mostly=mostly)
    if kind == "matches":
        column = draw(st.sampled_from([*STRING_COLUMNS, "untyped"]))
        return Matches(column, draw(st.sampled_from(PATTERNS)), mostly=mostly)
    columns, literals = draw(st.sampled_from(GROUPS))
    column = draw(st.sampled_from([*columns, "untyped"]))
    if kind == "in_set":
        return InSet(
            column, draw(st.lists(literals, min_size=1, max_size=3)), mostly=mostly
        )
    low, high = sorted(draw(st.lists(literals, min_size=2, max_size=2)))
    sides = draw(st.sampled_from(["both", "low", "high"]))
    return Between(
        column,
        low=None if sides == "high" else low,
        high=None if sides == "low" else high,
        mostly=mostly,
    )


class TestBuiltInRules:
    @given(table=tables(), rules=st.lists(row_rules(), min_size=1, max_size=3))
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

    @given(table=tables(), rules=st.lists(row_rules(), min_size=1, max_size=3))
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
