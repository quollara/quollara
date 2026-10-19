"""Examples of the IR specification, checked against the reference evaluator.

Generated tests compare runtimes with the reference on random data. These
examples pin the specification's explicit decisions so they are covered on
every run, whatever data is generated.
"""

import math
from typing import Any

import pytest

from quollara.core import ir

from .reference import evaluate

x = ir.col("x")


@pytest.mark.parametrize(
    ("expr", "value", "expected"),
    [
        pytest.param(x.matches("A$"), "A\n", False, id="dollar_is_end_of_string"),
        pytest.param(x.matches("A$"), "A", True, id="dollar_matches_at_end"),
        pytest.param(x.matches("B"), "ABC", True, id="matches_anywhere"),
        pytest.param(x.matches("(?i)^a"), "A", True, id="case_insensitive_flag"),
        pytest.param(x.str_len(), "é", 1, id="length_in_code_points"),
        pytest.param(x.gt(1e300), math.nan, True, id="nan_is_largest"),
        pytest.param(x.eq(ir.col("x")), math.nan, True, id="nan_equals_nan"),
        pytest.param(x.eq(0.0), -0.0, True, id="negative_zero_equals_zero"),
        pytest.param(x.is_in([1, 2]), None, None, id="is_in_null_is_null"),
        pytest.param(x.is_in([]), 1, False, id="is_in_empty_is_false"),
        pytest.param(x.between(1, 3), 3, True, id="between_is_inclusive"),
        pytest.param(x.between(1, 3), None, None, id="between_null_is_null"),
        pytest.param(x.lt("b"), "B", True, id="strings_in_code_point_order"),
    ],
)
def test_specification_examples(expr: ir.Expr, value: Any, expected: Any) -> None:
    assert evaluate(expr, [{"x": value}], 0) == expected
