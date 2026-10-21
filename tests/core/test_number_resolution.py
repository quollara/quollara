from decimal import Decimal

import pyarrow as pa
import pytest

from quollara.core import ir, typecheck
from quollara.core.errors import IRTypeError
from quollara.core.runtime import Plan
from quollara.core.typecheck import TypeFamily


@pytest.mark.parametrize(
    ("dtype", "value", "expected"),
    [
        (pa.int32(), 5, 5),
        (pa.int64(), 5.0, 5),
        (pa.int64(), -5.0, -5),
        (pa.int64(), Decimal("5.00"), 5),
        (pa.int64(), Decimal("-5"), -5),
        (pa.float32(), 1.5, 1.5),
        (pa.float64(), float("inf"), float("inf")),
        (pa.float64(), 0, 0.0),
        (pa.float64(), 2**53, float(2**53)),
        (pa.float64(), -(2**53), -float(2**53)),
        (pa.float64(), 2**53 + 2, float(2**53 + 2)),
        (pa.float64(), 2**100, float(2**100)),
        (pa.float64(), Decimal("0.5"), 0.5),
        (pa.float64(), Decimal("-1.25"), -1.25),
        (pa.decimal128(10, 2), Decimal("0.010"), Decimal("0.010")),
        (pa.decimal128(10, 2), 5, Decimal("5")),
        (pa.decimal128(10, 2), 0.01, Decimal("0.01")),
        (pa.decimal128(10, 2), -0.0, Decimal("-0.0")),
        (pa.decimal128(10, 2), 1e-20, Decimal("1e-20")),
        (pa.dictionary(pa.int32(), pa.float64()), 5, 5.0),
    ],
    ids=str,
)
@pytest.mark.parametrize("literal_first", [False, True])
def test_numbers_are_read_in_the_other_operands_family(
    dtype: pa.DataType,
    value: ir.LiteralValue,
    expected: ir.LiteralValue,
    literal_first: bool,
) -> None:
    schema = pa.schema([("x", dtype)])
    original = ir.lit(value).eq(ir.col("x")) if literal_first else ir.col("x").eq(value)

    assert typecheck.check(original, schema) is TypeFamily.BOOLEAN
    resolved = typecheck.resolve(original, schema)

    literal = resolved.left if literal_first else resolved.right
    assert isinstance(literal, ir.Lit)
    assert type(literal.value) is type(expected)
    assert literal.value == expected
    assert typecheck.resolve(resolved, schema) == resolved
    unchanged = original.left if literal_first else original.right
    assert unchanged == ir.lit(value)


@pytest.mark.parametrize("operator", list(ir.CompareOp))
def test_every_comparison_operator_resolves_literals(operator: ir.CompareOp) -> None:
    node = ir.Compare(operator, ir.col("x"), ir.lit(0.01))

    assert typecheck.resolve(node, pa.schema([("x", pa.decimal128(10, 2))])) == (
        ir.Compare(operator, ir.col("x"), ir.lit(Decimal("0.01")))
    )


@pytest.mark.parametrize(
    ("dtype", "node", "message"),
    [
        (
            pa.int64(),
            ir.col("score").between(0, 99.5),
            "between cannot compare col('score') (int64) with 99.5 (floating): "
            "it is not a whole number; write a whole number, such as 99 or 100",
        ),
        (
            pa.int64(),
            ir.col("score").is_in([0, Decimal("-1.5")]),
            "is_in cannot compare col('score') (int64) with -1.5 (decimal): "
            "it is not a whole number; write a whole number, such as -2 or -1",
        ),
        (
            pa.float64(),
            ir.col("score").lt(2**53 + 1),
            "lt cannot compare col('score') (double) with 9007199254740993 "
            "(integer): a double cannot hold it exactly; "
            "declare the column as an integer or a decimal",
        ),
        (
            pa.float64(),
            ir.lit(Decimal("0.1")).eq(ir.col("score")),
            "eq cannot compare 0.1 (decimal) with col('score') (double): "
            "a double cannot hold it exactly; write it as a float, 0.1",
        ),
    ],
    ids=str,
)
def test_unreadable_numbers_quote_the_expression_and_advice(
    dtype: pa.DataType, node: ir.Expr, message: str
) -> None:
    schema = pa.schema([("score", dtype)])

    with pytest.raises(IRTypeError) as excinfo:
        typecheck.check(node, schema)

    assert str(excinfo.value) == message
    with pytest.raises(IRTypeError) as excinfo:
        typecheck.resolve(node, schema)

    assert str(excinfo.value) == message


@pytest.mark.parametrize("dtype", [pa.int64(), pa.decimal128(10, 2)])
@pytest.mark.parametrize("value", [float("inf"), -float("inf")])
def test_nonfinite_float_cannot_be_read_as_an_integer_or_decimal(
    dtype: pa.DataType, value: float
) -> None:
    schema = pa.schema([("x", dtype)])

    with pytest.raises(IRTypeError, match=r"it is not finite; write a finite number$"):
        typecheck.check(ir.col("x").eq(value), schema)


@pytest.mark.parametrize(
    "value", [10**400, Decimal("1e400"), Decimal("1e-400")], ids=str
)
def test_float_overflow_and_underflow_are_type_errors(
    value: int | Decimal,
) -> None:
    with pytest.raises(IRTypeError, match="a double cannot hold it exactly;"):
        typecheck.check(ir.col("x").eq(value), pa.schema([("x", pa.float64())]))


@pytest.mark.parametrize(
    ("node", "message"),
    [
        (
            ir.col("i").ge(ir.col("f")),
            "ge cannot compare col('i') (int64) with col('f') (double): "
            "columns of different number types; declare one type for both, "
            "such as with schema=",
        ),
        (
            ir.col("i").eq(ir.col("f").add(1.0)),
            "eq cannot compare col('i') (int64) with col('f').add(1.0) "
            "(floating): values of different number types; declare one number "
            "type for their columns, such as with schema=",
        ),
        (
            ir.lit(1).eq(1.0),
            "eq cannot compare 1 (integer) with 1.0 (floating): "
            "values of different number types; write both as one type",
        ),
        (
            ir.lit(Decimal("1")).is_in([1]),
            "is_in cannot compare 1 (decimal) with 1 (integer): "
            "values of different number types; write both as one type",
        ),
        (
            ir.lit(1).between(0, 2.0),
            "between cannot compare 1 (integer) with 2.0 (floating): "
            "values of different number types; write both as one type",
        ),
    ],
    ids=str,
)
def test_two_numeric_operands_of_different_families_are_refused(
    node: ir.Expr, message: str
) -> None:
    fields: list[tuple[str, pa.DataType]] = [("i", pa.int64()), ("f", pa.float64())]
    with pytest.raises(IRTypeError) as excinfo:
        typecheck.check(node, pa.schema(fields))

    assert str(excinfo.value) == message


def test_nested_comparisons_resolve_in_tuples_aggregations_and_expressions() -> None:
    schema = pa.schema([("x", pa.decimal128(10, 2))])
    x = ir.col("x")
    node = ir.count_where(
        ir.count_true(~x.between(0.01, 100), x.is_in([0.1, 1])).add(1).gt(2.0)
        | x.add(Decimal("1.00")).lt(0.5)
    )

    resolved = typecheck.resolve(node, schema)

    assert resolved == ir.count_where(
        ir.count_true(
            ~x.between(Decimal("0.01"), Decimal("100")),
            x.is_in([Decimal("0.1"), Decimal("1")]),
        )
        .add(1)
        .gt(2)
        | x.add(Decimal("1.00")).lt(Decimal("0.5"))
    )


def test_check_plan_resolves_metrics_conditions_and_scopes_and_keeps_errors() -> None:
    fields: list[tuple[str, pa.DataType]] = [
        ("x", pa.decimal128(10, 2)),
        ("i", pa.int64()),
    ]
    schema = pa.schema(fields)
    x = ir.col("x")
    plan = Plan(
        metrics={
            "ok": ir.count_where(x.gt(0.01)),
            "bad": ir.count_where(x.eq(ir.col("i"))),
        },
        failing_rows={"cond": x.is_in([0.01, 2])},
        failing_rows_limit=3,
        scopes={"ok": x.between(0, 100.0), "cond": x.le(10.0)},
    )

    checked = typecheck.check_plan(plan, schema)

    assert checked.plan == Plan(
        metrics={"ok": ir.count_where(x.gt(Decimal("0.01")))},
        failing_rows={"cond": x.is_in([Decimal("0.01"), Decimal("2")])},
        failing_rows_limit=3,
        scopes={
            "ok": x.between(Decimal("0"), Decimal("100.0")),
            "cond": x.le(Decimal("10.0")),
        },
    )
    assert list(checked.errors) == ["bad"]
    assert "columns of different number types" in checked.errors["bad"]


@pytest.mark.parametrize("value", [0, 0.5, float("inf"), Decimal("0.1")])
def test_untyped_columns_keep_literals_as_written(value: ir.LiteralValue) -> None:
    schema = pa.schema([("x", pa.null())])
    node = ir.col("x").eq(value)

    assert typecheck.check(node, schema) is TypeFamily.BOOLEAN
    assert typecheck.resolve(node, schema) == node


def test_between_checks_bound_order_in_the_declared_number_family() -> None:
    schema = pa.schema([("x", pa.decimal128(20, 18))])
    upper = Decimal("0.100000000000000001")
    node = ir.col("x").between(0.1, upper)

    assert typecheck.check(node, schema) is TypeFamily.BOOLEAN
    assert typecheck.resolve(node, schema) == ir.col("x").between(Decimal("0.1"), upper)


def test_bound_order_after_resolution_is_an_isolated_plan_error() -> None:
    schema = pa.schema([("x", pa.decimal128(20, 18))])
    node = ir.col("x").between(Decimal("0.100000000000000001"), 0.1)
    plan = Plan(metrics={"bad": ir.count_where(node), "ok": ir.row_count()})

    checked = typecheck.check_plan(plan, schema)

    assert checked.plan == Plan(metrics={"ok": ir.row_count()})
    assert checked.errors == {
        "bad": "between bounds are reversed: 0.100000000000000001 is greater than 0.1"
    }
