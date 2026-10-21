import dataclasses
import inspect
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.runtime import Plan
from quollara.runtimes.polars import PolarsRuntime

ABSTRACT_NODES = (ir.Node, ir.Expr, ir.Agg)
CONCRETE_NODES = [
    node
    for _, node in inspect.getmembers(ir, inspect.isclass)
    if issubclass(node, ir.Node)
    and dataclasses.is_dataclass(node)
    and node not in ABSTRACT_NODES
]


def test_name_is_polars() -> None:
    assert PolarsRuntime().name == "polars"


def test_concrete_nodes_are_discovered() -> None:
    assert ir.Col in CONCRETE_NODES
    assert ir.CountWhere in CONCRETE_NODES


@pytest.mark.parametrize("node_type", CONCRETE_NODES, ids=lambda n: n.__name__)
def test_supports_every_node_defined_in_the_ir(node_type: type[ir.Node]) -> None:
    assert PolarsRuntime().supports(node_type)


@pytest.mark.parametrize("node_type", ABSTRACT_NODES, ids=lambda n: n.__name__)
def test_does_not_support_abstract_base_nodes(node_type: type[ir.Node]) -> None:
    assert not PolarsRuntime().supports(node_type)


def test_pattern_the_engine_rejects_is_an_error_for_that_metric() -> None:
    table = pa.table({"p": ["aaa", None]})
    plan = Plan(
        metrics={
            "bad": ir.count_where(ir.col("p").matches("a{,3}")),
            "rows": ir.row_count(),
        }
    )

    result = PolarsRuntime().compute(table, plan)

    assert result.values == {"rows": 2}
    assert result.errors["bad"].startswith("polars cannot compile pattern 'a{,3}': ")


ZONED_YEAR_ONE = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5)))
LITERALS = pa.table(
    {
        "n": [1, None],
        "d": pa.array([Decimal("1.00"), None], pa.decimal128(10, 2)),
        "t": pa.array(
            [datetime(2026, 10, 21, tzinfo=UTC), None], pa.timestamp("us", "UTC")
        ),
    }
)


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        (ir.col("n").lt(2**127 - 1), 1),
        (ir.col("n").gt(-(2**127)), 1),
        (ir.col("d").lt(Decimal("1" * 38)), 1),
        (ir.col("d").lt(Decimal("1.5E+37")), 1),
        (ir.col("d").gt(Decimal("1E-38")), 1),
        (ir.col("d").lt(Decimal("0." + "1" * 38)), 0),
    ],
    ids=[
        "int_max",
        "int_min",
        "38_digits",
        "38_digits_exponent",
        "scale_38",
        "fraction_38",
    ],
)
def test_a_literal_at_polars_limits_is_computed(
    condition: ir.Expr, expected: int
) -> None:
    plan = Plan(metrics={"fits": ir.count_where(condition)})

    result = PolarsRuntime().compute(LITERALS, plan)

    assert result.errors == {}
    assert result.values == {"fits": expected}


BEYOND_LIMITS = [
    pytest.param(
        ir.col("n").lt(2**127),
        "polars cannot represent the literal 170141183460469231731687303715884105728: "
        "integers must be between -2**127 and 2**127 - 1",
        id="int_above",
    ),
    pytest.param(
        ir.col("n").gt(-(2**127) - 1),
        "polars cannot represent the literal -170141183460469231731687303715884105729: "
        "integers must be between -2**127 and 2**127 - 1",
        id="int_below",
    ),
    pytest.param(
        ir.col("n").is_in([1, 2**130]),
        "polars cannot represent the literal 1361129467683753853853498429727072845824: "
        "integers must be between -2**127 and 2**127 - 1",
        id="int_in_set",
    ),
    pytest.param(
        ir.col("d").lt(Decimal("1" * 39)),
        f"polars cannot represent the literal Decimal('{'1' * 39}'): "
        "decimals must have at most 38 digits",
        id="39_digits",
    ),
    pytest.param(
        ir.col("d").lt(Decimal("1E+38")),
        "polars cannot represent the literal Decimal('1E+38'): "
        "decimals must have at most 38 digits",
        id="39_digits_exponent",
    ),
    pytest.param(
        # Polars translates this one, then panics when computing it.
        ir.col("d").gt(Decimal("1E-39")),
        "polars cannot represent the literal Decimal('1E-39'): "
        "decimals must have at most 38 digits",
        id="scale_39",
    ),
]


@pytest.mark.parametrize(("condition", "message"), BEYOND_LIMITS)
def test_a_literal_polars_cannot_hold_is_an_error_for_that_metric(
    condition: ir.Expr, message: str
) -> None:
    plan = Plan(metrics={"bad": ir.count_where(condition), "rows": ir.row_count()})

    result = PolarsRuntime().compute(LITERALS, plan)

    assert result.values == {"rows": 2}
    assert result.errors == {"bad": message}


@pytest.mark.parametrize(("condition", "message"), BEYOND_LIMITS)
def test_a_literal_polars_cannot_hold_is_an_error_for_that_condition(
    condition: ir.Expr, message: str
) -> None:
    plan = Plan(
        metrics={"rows": ir.row_count()},
        failing_rows={"bad": condition, "missing": ir.col("n").is_null()},
    )

    result = PolarsRuntime().compute(LITERALS, plan)

    assert result.errors == {"bad": message}
    assert result.failing_rows is not None
    assert result.failing_rows.for_check("missing").column("n").to_pylist() == [None]


@pytest.mark.parametrize(("condition", "message"), BEYOND_LIMITS)
def test_a_literal_polars_cannot_hold_in_where_is_an_error_for_what_it_limits(
    condition: ir.Expr, message: str
) -> None:
    plan = Plan(
        metrics={"scoped": ir.row_count(), "rows": ir.row_count()},
        scopes={"scoped": condition},
    )

    result = PolarsRuntime().compute(LITERALS, plan)

    assert result.values == {"rows": 2}
    assert result.errors == {"scoped": f"where=: {message}"}


def test_a_value_polars_cannot_translate_is_an_error_for_its_key_only() -> None:
    # Converting this zoned literal to UTC leaves Python's range of dates.
    early = ir.col("t").gt(ZONED_YEAR_ONE)
    plan = Plan(
        metrics={"bad": ir.count_where(early), "scoped": ir.row_count()},
        failing_rows={"bad_rows": early, "missing": ir.col("n").is_null()},
        scopes={"scoped": early},
    )

    result = PolarsRuntime().compute(LITERALS, plan)

    message = (
        "polars could not translate the expression: "
        "OverflowError: date value out of range"
    )
    assert result.errors == {
        "bad": message,
        "bad_rows": message,
        "scoped": f"where=: {message}",
    }
    assert result.failing_rows is not None
    assert result.failing_rows.check_ids == ("missing",)
