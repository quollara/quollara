"""Means with independently specified reference values and runtime bounds."""

import math
import sys
from decimal import Decimal

import pyarrow as pa
import pytest

LARGEST = sys.float_info.max

EXTREME_MEANS = [
    pytest.param([1e308, 1e308], 1e308, id="sum_beyond_float64"),
    pytest.param([-1e308, -1e308], -1e308, id="negative_sum_beyond_float64"),
    pytest.param([1e308, 1e308, -1e308, -1e308], 0.0, id="overflowing_sums_cancel"),
    # A runtime result of 0.0 is within the mean's accuracy for these inputs;
    # the reference still returns the exact mean, rounded once, of 0.2.
    pytest.param([1, 1e16, 1e16, -1e16, -1e16], 0.2, id="cancellation_residual"),
    pytest.param(
        [1, 1e308, 1e308, -1e308, -1e308],
        0.2,
        id="overflowing_cancellation_residual",
    ),
    pytest.param([LARGEST] * 3, LARGEST, id="largest_float"),
    pytest.param([1e308, None, 1e308], 1e308, id="missing_values_skipped"),
    pytest.param([math.inf, 1.0], math.inf, id="infinity"),
    pytest.param([-math.inf, 1.0], -math.inf, id="negative_infinity"),
    pytest.param([math.inf, -math.inf], math.nan, id="both_infinities"),
    pytest.param([math.inf, math.nan], math.nan, id="nan_and_infinity"),
    pytest.param([math.ulp(0.0), math.ulp(0.0), 0.0], math.ulp(0.0), id="subnormals"),
]
"""Float64 values, and their mean as ``ir.Mean`` defines it."""

TYPED_MEANS = [
    pytest.param(pa.float32(), [16777216, 1], id="float32_widened_mean"),
    pytest.param(pa.int64(), [2**53 + 1, 2**53 + 2], id="large_integers"),
    pytest.param(
        pa.decimal128(38, 10),
        [
            Decimal("9007199254740993.0000000001"),
            Decimal("9007199254740994.0000000001"),
        ],
        id="large_decimals",
    ),
    pytest.param(pa.float32(), [], id="empty_float32"),
    pytest.param(pa.float32(), [None, None], id="null_float32"),
]
"""Cases that exercise the accuracy contract across numeric storage types."""
