"""Means of extreme values, which every evaluator must compute alike."""

import math
import sys

import pytest

LARGEST = sys.float_info.max

EXTREME_MEANS = [
    pytest.param([1e308, 1e308], 1e308, id="sum_beyond_float64"),
    pytest.param([-1e308, -1e308], -1e308, id="negative_sum_beyond_float64"),
    pytest.param([1e308, 1e308, -1e308, -1e308], 0.0, id="overflowing_sums_cancel"),
    pytest.param([LARGEST] * 3, LARGEST, id="largest_float"),
    pytest.param([1e308, None, 1e308], 1e308, id="missing_values_skipped"),
    pytest.param([math.inf, 1.0], math.inf, id="infinity"),
    pytest.param([-math.inf, 1.0], -math.inf, id="negative_infinity"),
    pytest.param([math.inf, -math.inf], math.nan, id="both_infinities"),
    pytest.param([math.inf, math.nan], math.nan, id="nan_and_infinity"),
]
"""Float64 values, and their mean as ``ir.Mean`` defines it."""
