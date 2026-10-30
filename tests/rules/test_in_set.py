import math
from datetime import date

import pytest

from quollara.core import ir
from quollara.core.rule import Outcome
from quollara.rules import InSet

CATEGORIES = ["TOW TRUCK OWNER", "BUILDING RENOVATOR"]


class TestInSet:
    def test_values_are_stored_as_a_tuple_and_rules_stay_hashable(self) -> None:
        rule = InSet("Category", CATEGORIES)

        assert rule.values == tuple(CATEGORIES)
        assert hash(rule) == hash(InSet("Category", tuple(CATEGORIES)))

    def test_metrics_and_failing_rows(self) -> None:
        rule = InSet("Category", CATEGORIES)
        outside = ~ir.col("Category").is_in(CATEGORIES)

        assert rule.metrics() == {
            "rows": ir.row_count(),
            "values": ir.count(ir.col("Category")),
            "failing": ir.count_where(outside),
            "invalid": ir.count_invalid(),
        }
        assert rule.failing_rows() == outside

    @pytest.mark.parametrize(
        ("failing", "mostly", "passed"),
        [(0, 1.0, True), (1, 1.0, False), (2, 0.98, True), (3, 0.98, False)],
    )
    def test_passes_when_the_allowed_share_reaches_mostly(
        self, failing: int, mostly: float, passed: bool
    ) -> None:
        outcome = InSet("Category", CATEGORIES, mostly=mostly).evaluate(
            {"rows": 104, "values": 100, "failing": failing}
        )

        assert outcome.passed is passed
        assert outcome.failing == failing
        assert outcome.message == f"{failing} of 100 values are not in the set"
        assert (outcome.skipped, outcome.missing_columns) == (4, ("Category",))

    def test_no_present_values_passes_vacuously_skipping_every_row(self) -> None:
        outcome = InSet("Category", CATEGORIES).evaluate(
            {"rows": 2, "values": 0, "failing": 0}
        )

        assert outcome == Outcome.vacuous_pass(
            "no values to check", skipped=2, missing_columns=["Category"]
        )

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (InSet("c", ["A", "B"]), "c is one of 'A', 'B'"),
            (
                InSet("c", list("ABCDEFG")),
                "c is one of 'A', 'B', 'C', 'D', 'E' and 2 more",
            ),
            (
                InSet("w", [1, 2], mostly=0.5),
                "w is one of 1, 2 in at least 50% of present values",
            ),
        ],
    )
    def test_describe_lists_up_to_five_values(
        self, rule: InSet, description: str
    ) -> None:
        assert rule.describe() == description

    @pytest.mark.parametrize(
        ("values", "error", "message"),
        [
            ([], ValueError, "at least one allowed value"),
            ("AB", TypeError, "not a string"),
            (["A", None], ValueError, "use is_null"),
            ([math.nan], ValueError, "cannot be NaN"),
            ([object()], TypeError, "unsupported literal type"),
        ],
    )
    def test_invalid_sets_fail_when_created(
        self, values: list[object], error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            InSet("c", values)  # type: ignore[arg-type]

    def test_check_id(self) -> None:
        assert InSet("Category", CATEGORIES).check_id == "in_set:Category"

    def test_the_description_shows_values_as_written(self) -> None:
        assert InSet("folder", [r"C:\data"]).describe() == r"folder is one of 'C:\data'"
        assert InSet("day", [date(2026, 1, 1)]).describe() == "day is one of 2026-01-01"
