"""Example rows and runs share the meaning of numbers and explicit patterns."""

from decimal import Decimal

import pyarrow as pa
import pytest

import quollara as qa
from quollara.core import ir
from quollara.core.errors import IRTypeError
from quollara.core.rule import Rule


@pytest.mark.parametrize(
    ("rule", "table", "verdicts"),
    [
        (
            qa.rules.Between("x", 0.01, 100),
            pa.table({"x": [Decimal("0.00"), Decimal("0.01"), None]}),
            ("fails", "passes", "skipped: x is missing"),
        ),
        (
            qa.rules.InSet("x", [0.01, 1]),
            pa.table({"x": [Decimal("0.01"), Decimal("1"), Decimal("2")]}),
            ("passes", "passes", "fails"),
        ),
        (
            qa.rules.Satisfies(ir.lit(0.01).eq(ir.col("x"))),
            pa.table({"x": [Decimal("0.01"), Decimal("0.02")]}),
            ("passes", "fails"),
        ),
        (
            qa.rules.NotNull("x", where=ir.col("price").ge(0.01)),
            pa.table({"price": [Decimal("0.01"), Decimal("0")], "x": [None, 1]}),
            ("fails", "out of scope"),
        ),
        (
            qa.rules.Satisfies(ir.col("x").eq(2**53)),
            pa.table({"x": [float(2**53), float(2**53 + 2)]}),
            ("passes", "fails"),
        ),
        (
            qa.rules.Satisfies(ir.col("x").eq(0.1)),
            pa.table({"x": pa.array([0.1, None], pa.float32())}),
            ("fails", "skipped: x is missing"),
        ),
        (
            qa.rules.Satisfies(ir.col("x").eq(ir.col("y"))),
            pa.table({"x": [2**53 + 1], "y": [2**53]}),
            ("fails",),
        ),
        (
            qa.rules.Matches("x", r"^[A-Za-z0-9_]+$"),
            pa.table({"x": ["m²", "A1", "\u0661", "a\u0301"]}),
            ("fails", "passes", "fails", "fails"),
        ),
        (
            qa.rules.Matches("x", r"^[^ \t\r\n](.*[^ \t\r\n])?$"),
            pa.table({"x": ["Bistro\x1f", "Bistro ", "Bistro"]}),
            ("passes", "fails", "passes"),
        ),
    ],
    ids=[
        "decimal-bounds",
        "decimal-set",
        "literal-left",
        "scope",
        "float-boundary",
        "float32-literal",
        "integer-columns",
        "explicit-word-characters",
        "explicit-whitespace",
    ],
)
def test_evaluate_and_runs_agree_on_explicit_meanings(
    rule: Rule, table: pa.Table, verdicts: tuple[str, ...]
) -> None:
    failures = qa.export.Memory()
    result = qa.run(
        qa.Suite("s", dataset=qa.sources.InMemory(table), checks=[rule]),
        failing_rows=failures,
    ).checks[0]
    tried = qa.testing.evaluate(rule, table)

    assert result.error is None
    assert tried.verdicts == verdicts
    assert tried.passed == (result.status is qa.Status.PASSED)
    assert tried.outcome.failing_count == result.failing_count
    assert tried.outcome.skipped == result.skipped
    assert tried.outcome.message == result.message
    exported = failures.for_check(rule)
    assert exported.select(table.column_names).to_pylist() == [
        table.to_pylist()[i] for i in tried.failing
    ]


@pytest.mark.parametrize(
    ("rule", "table"),
    [
        (qa.rules.Between("x", 0, 99.5), pa.table({"x": [99]})),
        (qa.rules.Satisfies(ir.col("x").lt(2**53 + 1)), pa.table({"x": [1.0]})),
        (qa.rules.Satisfies(ir.col("x").eq(Decimal("0.1"))), pa.table({"x": [0.1]})),
        (
            qa.rules.Satisfies(ir.col("x").eq(ir.col("y"))),
            pa.table({"x": [2**53 + 1], "y": [float(2**53)]}),
        ),
        (
            qa.rules.Satisfies(ir.col("x").eq(ir.col("y").add(1.0))),
            pa.table({"x": [1], "y": [0.0]}),
        ),
        (qa.rules.Satisfies(ir.lit(1).eq(1.0)), pa.table({"x": [1]})),
        (
            qa.rules.NotNull("x", where=ir.col("x").lt(2**53 + 1)),
            pa.table({"x": [1.0]}),
        ),
    ],
    ids=[
        "fractional-integer",
        "large-float",
        "inexact-decimal",
        "mixed-columns",
        "mixed-expression",
        "mixed-literals",
        "scope",
    ],
)
def test_evaluate_raises_the_same_numeric_error_as_a_run(
    rule: Rule, table: pa.Table
) -> None:
    result = qa.run(
        qa.Suite("s", dataset=qa.sources.InMemory(table), checks=[rule])
    ).checks[0]

    assert result.status is qa.Status.ERROR
    with pytest.raises(IRTypeError) as excinfo:
        qa.testing.evaluate(rule, table)
    assert str(excinfo.value) == result.error
