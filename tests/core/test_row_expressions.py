"""The new row-expression vocabulary and its portable type boundaries."""

from decimal import Decimal, localcontext

import pyarrow as pa
import pytest

from quollara.core import ir, typecheck
from quollara.core.errors import IRTypeError
from quollara.core.reference import evaluate
from quollara.core.words import in_words


def test_builders_render_walk_validate_and_hash() -> None:
    a, b = ir.col("a"), ir.col("b")
    total = a + b
    assert total == a.add(b) == ir.Add(a, b)
    assert 1 + a == ir.lit(1).add(a)
    assert str(total.eq(3)) == "col('a').add(col('b')).eq(3)"
    date = a.is_valid_date()
    assert str(date) == "col('a').is_valid_date(format='%Y-%m-%d')"
    assert in_words(date) == "a is a valid calendar date in '%Y-%m-%d' format"
    count = ir.count_true(date, b.is_null())
    assert str(count) == (
        "count_true(col('a').is_valid_date(format='%Y-%m-%d'), col('b').is_null())"
    )
    assert ir.referenced_columns(count) == ("a", "b")
    assert list(ir.walk(count)) == [count, date, a, b.is_null(), b]
    ir.validate(count)
    assert hash(count) == hash(ir.count_true(date, b.is_null()))


def test_date_formats_and_non_expression_count_inputs_are_rejected() -> None:
    with pytest.raises(ValueError, match="only format"):
        ir.col("date").is_valid_date(format="%d/%m/%Y")
    with pytest.raises(TypeError, match="IR expression"):
        ir.count_true(True)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="IR expression"):
        ir.validate(ir.CountTrue((True,)))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (pa.int8(), pa.int32(), pa.int64()),
        (pa.int64(), pa.null(), pa.int64()),
        (pa.null(), pa.null(), pa.int64()),
        (pa.float32(), pa.float64(), pa.float64()),
        (pa.decimal128(10, 2), pa.decimal128(8, 2), pa.decimal128(11, 2)),
        (pa.null(), pa.decimal128(5, 2), pa.decimal128(6, 2)),
    ],
)
def test_addition_has_a_portable_physical_type(
    a: pa.DataType, b: pa.DataType, expected: pa.DataType
) -> None:
    schema = pa.schema([("a", a), ("b", b)])
    expr = ir.col("a") + ir.col("b")
    assert typecheck.addition_type(expr, schema) == expected
    assert typecheck.check(expr, schema) is typecheck.family_of(expected)


@pytest.mark.parametrize(
    ("a", "b", "message"),
    [
        (pa.int64(), pa.float64(), "implicit mixed"),
        (pa.int64(), pa.decimal128(10, 0), "implicit mixed"),
        (pa.uint64(), pa.uint64(), "signed integers"),
        (pa.float16(), pa.float32(), "Float32/Float64"),
        (pa.decimal256(20, 2), pa.decimal128(20, 2), "decimal128"),
        (pa.decimal128(10, 1), pa.decimal128(10, 2), "same nonnegative scale"),
        (pa.decimal128(10, -1), pa.decimal128(10, -1), "same nonnegative scale"),
        (pa.decimal128(38, 2), pa.decimal128(5, 2), "precision 39"),
        (pa.string(), pa.string(), "expects a number"),
    ],
)
def test_unsupported_additions_fail_before_execution(
    a: pa.DataType, b: pa.DataType, message: str
) -> None:
    with pytest.raises(IRTypeError, match=message):
        typecheck.check(ir.col("a") + ir.col("b"), pa.schema([("a", a), ("b", b)]))


def test_nested_decimal_additions_reserve_a_carry_digit_at_each_step() -> None:
    a = ir.col("a")
    schema = pa.schema([("a", pa.decimal128(36, 2))])
    assert typecheck.addition_type((a + a) + a, schema) == pa.decimal128(38, 2)
    with pytest.raises(IRTypeError, match="precision 39"):
        typecheck.check(((a + a) + a) + a, schema)


@pytest.mark.parametrize("literal", [2**63, -(2**63) - 1, Decimal("1E+38")])
def test_out_of_range_literals_are_rejected(literal: int | Decimal) -> None:
    with pytest.raises(IRTypeError, match="literals must fit"):
        typecheck.check(ir.lit(literal) + literal, pa.schema([]))


def test_string_and_boolean_type_requirements() -> None:
    schema = pa.schema([("a", pa.int64())])
    with pytest.raises(IRTypeError, match="is_valid_date expects a string"):
        typecheck.check(ir.col("a").is_valid_date(), schema)
    with pytest.raises(IRTypeError, match="count_true expects a boolean"):
        typecheck.check(ir.count_true(ir.col("a")), schema)


def test_reference_decimal_addition_ignores_the_callers_rounding_context() -> None:
    with localcontext() as context:
        context.prec = 2
        actual = evaluate(
            ir.col("a") + ir.col("b"),
            [
                {
                    "a": Decimal("99999999999999999999999999999999999.99"),
                    "b": Decimal("0.01"),
                }
            ],
            0,
        )
    assert actual == Decimal("100000000000000000000000000000000000.00")


def test_reference_integer_overflow_is_visible() -> None:
    with pytest.raises(OverflowError, match="signed Int64"):
        evaluate(ir.col("a") + 1, [{"a": 2**63 - 1}], 0)
