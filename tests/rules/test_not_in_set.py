import math

import pytest

from quollara.core import ir
from quollara.core.rule import Outcome, Requirement, Unit
from quollara.rules import NotInSet


def _are(count: int) -> str:
    """The verb for a count, as the message writes it."""
    return "is" if count == 1 else "are"


PLACEHOLDERS = ["0000000000", "unknown"]


class TestNotInSet:
    def test_values_are_stored_as_a_tuple_and_rules_stay_hashable(self) -> None:
        rule = NotInSet("phone", PLACEHOLDERS)

        assert rule.values == tuple(PLACEHOLDERS)
        assert hash(rule) == hash(NotInSet("phone", tuple(PLACEHOLDERS)))

    def test_metrics_and_failing_rows(self) -> None:
        rule = NotInSet("phone", PLACEHOLDERS)
        forbidden = ir.col("phone").is_in(PLACEHOLDERS)

        assert rule.metrics() == {
            "rows": ir.row_count(),
            "values": ir.count(ir.col("phone")),
            "failing": ir.count_where(forbidden),
            "invalid": ir.count_invalid(),
        }
        assert rule.failing_rows() == forbidden

    @pytest.mark.parametrize(
        ("failing", "mostly", "passed", "share"),
        [(0, 1.0, True, 1.0), (1, 1.0, False, 0.99), (2, 0.98, True, 0.98)],
    )
    def test_passes_when_the_share_not_forbidden_reaches_mostly(
        self, failing: int, mostly: float, passed: bool, share: float
    ) -> None:
        outcome = NotInSet("phone", PLACEHOLDERS, mostly=mostly).evaluate(
            {"rows": 104, "values": 100, "failing": failing}
        )

        assert outcome == Outcome(
            passed=passed,
            observed=share,
            unit=Unit.SHARE,
            required=Requirement(minimum=mostly),
            failing=failing,
            skipped=4,
            missing_columns=("phone",),
            message=f"{failing} of 100 values {_are(failing)} forbidden",
        )

    def test_invalid_rows_count_against_the_share(self) -> None:
        outcome = NotInSet("phone", PLACEHOLDERS).evaluate(
            {"rows": 3, "values": 3, "failing": 0, "invalid": 1}
        )

        assert (outcome.passed, outcome.observed) == (False, 0.75)

    def test_no_present_values_passes_vacuously_skipping_every_row(self) -> None:
        outcome = NotInSet("phone", PLACEHOLDERS).evaluate(
            {"rows": 2, "values": 0, "failing": 0}
        )

        assert outcome == Outcome.vacuous_pass(
            "no values to check", skipped=2, missing_columns=["phone"]
        )

    @pytest.mark.parametrize(
        ("rule", "description"),
        [
            (NotInSet("c", ["A"]), "c is not 'A'. Rows missing c are skipped."),
            (
                NotInSet("c", ["A", "B"]),
                "c is none of 'A', 'B'. Rows missing c are skipped.",
            ),
            (
                NotInSet("c", list("ABCDEFG")),
                "c is none of 'A', 'B', 'C', 'D', 'E' and 2 more. "
                "Rows missing c are skipped.",
            ),
            (
                NotInSet("w", [0], mostly=0.5),
                "w is not 0 in at least 50% of present values. "
                "Rows missing w are skipped.",
            ),
        ],
    )
    def test_describe_lists_up_to_five_values(
        self, rule: NotInSet, description: str
    ) -> None:
        assert rule.describe() == description

    @pytest.mark.parametrize(
        ("values", "error", "message"),
        [
            ([], ValueError, "at least one forbidden value"),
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
            NotInSet("c", values)

    def test_check_id(self) -> None:
        assert NotInSet("phone", PLACEHOLDERS).check_id == "not_in_set:phone"


class TestNotInSetOverColumns:
    def test_a_row_fails_where_its_combination_is_forbidden(self) -> None:
        rule = NotInSet(["lat", "lon"], [(0, 0)])
        forbidden = ir.col("lat").eq(0) & ir.col("lon").eq(0)

        assert rule.failing_rows() == forbidden
        assert rule.metrics()["failing"] == ir.count_where(forbidden)

    def test_rows_missing_a_value_are_skipped_naming_the_columns(self) -> None:
        outcome = NotInSet(["lat", "lon"], [(0, 0)]).evaluate(
            {"rows": 5, "values": 3, "failing": 1, "missing_0": 2, "missing_1": 2}
        )

        assert (outcome.failing, outcome.skipped) == (1, 2)
        assert outcome.missing_columns == ("lat", "lon")
        assert outcome.message == "1 of 3 rows has a forbidden combination"

    @pytest.mark.parametrize(
        ("values", "description"),
        [
            (
                [(0, 0)],
                "(lat, lon) is not (0, 0). "
                "Rows missing any of these values are skipped.",
            ),
            (
                [(0, 0), (1, 1)],
                "(lat, lon) is none of (0, 0), (1, 1). "
                "Rows missing any of these values are skipped.",
            ),
        ],
    )
    def test_describe_states_the_combinations(
        self, values: list[tuple[int, int]], description: str
    ) -> None:
        assert NotInSet(["lat", "lon"], values).describe() == description
