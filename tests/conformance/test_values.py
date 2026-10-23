import math
from decimal import Decimal

import pytest

from .values import same, within_mean_accuracy


class TestSame:
    @pytest.mark.parametrize(
        ("actual", "expected", "equal"),
        [
            (1.0, 1.0, True),
            (1.0, math.nextafter(1.0, math.inf), False),
            (0.0, math.ulp(0.0), False),
            (math.nan, math.nan, True),
            (math.nan, 0.0, False),
            (math.inf, math.inf, True),
            (math.inf, -math.inf, False),
            (1.0, 1, False),
            (True, 1, False),
        ],
    )
    def test_only_identical_types_and_values_match(
        self, actual: object, expected: object, equal: bool
    ) -> None:
        assert same(actual, expected) is equal


class TestWithinMeanAccuracy:
    @pytest.mark.parametrize(
        ("actual", "values", "accepted"),
        [
            (None, [], True),
            (None, [None, None], True),
            (0.0, [], False),
            (None, [0.0], False),
            (1, [1], False),
            (True, [1], False),
            (math.nan, [math.nan, 1.0], True),
            (math.nan, [math.inf, -math.inf], True),
            (math.nan, [1.0], False),
            (math.inf, [math.inf, 1.0], True),
            (-math.inf, [-math.inf, 1.0], True),
            (math.inf, [-math.inf, 1.0], False),
            (1.0, [math.inf], False),
            (math.inf, [1e308, 1e308], False),
            (1e308, [1e308, 1e308], True),
            (0.0, [1e308, 1e308], False),
            (8388608.5, [16777216.0, 1.0], True),
            (8388608.0, [16777216.0, 1.0], False),
            (0.0, [1.0, 1e16, 1e16, -1e16, -1e16], True),
            (0.0, [1.0, 1.0, 1.0, -1.0, -1.0], False),
            (0.2, [1.0, 1e16, 1e16, -1e16, -1e16], True),
            (10.0, [1.0, 1e16, 1e16, -1e16, -1e16], False),
            (0.15, [Decimal("0.1"), Decimal("0.2")], True),
            (1.0 + 2 * math.ulp(1.0), [1.0], True),
            (1.0 + 3 * math.ulp(1.0), [1.0], False),
            (1.0 + 3 * math.ulp(1.0), [1.0, *([None] * 100)], False),
            (0.0, [math.ulp(0.0)], True),
            (4 * math.ulp(0.0), [math.ulp(0.0)], False),
        ],
    )
    def test_exact_center_and_input_scale_define_the_allowed_error(
        self,
        actual: object,
        values: list[int | float | Decimal | None],
        accepted: bool,
    ) -> None:
        assert within_mean_accuracy(actual, iter(values)) is accepted
