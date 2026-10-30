from dataclasses import dataclass

import pyarrow as pa
import pytest

from quollara.core.capture import FailingRows, InMemoryRows

ROWS = pa.table(
    {
        "Licence No.": pa.array([None, "B02-3", None], pa.string_view()),
        "Ward": [25, None, 7],
    }
)


FAILING = FailingRows(
    rows=ROWS,
    indices={
        "not_null:Licence No.": pa.array([0, 2], pa.int32()),
        "not_null:Ward": pa.array([1], pa.int32()),
        "no_failures": pa.array([], pa.int32()),
    },
)


@dataclass(frozen=True)
class RuleLike:
    check_id: str


class TestFailingRows:
    def test_invalid_rows_are_held_apart_from_the_failing_ones(self) -> None:
        held = FailingRows(
            rows=ROWS,
            indices={"not_null:Ward": pa.array([1], pa.int32())},
            invalid={"not_null:Ward": pa.array([0, 2], pa.int64())},
        )

        assert held.invalid_for("not_null:Ward").column("Ward").to_pylist() == [25, 7]
        assert held.invalid_for(RuleLike("not_null:Ward")).num_rows == 2
        # A row held only because it was invalid failed no check.
        assert held.combined().column("Ward").to_pylist() == [None]

    def test_a_check_without_invalid_rows_has_none(self) -> None:
        assert FAILING.invalid_for("not_null:Ward").schema == ROWS.schema
        assert FAILING.invalid_for("not_null:Ward").num_rows == 0
        with pytest.raises(KeyError, match="no failing rows were captured"):
            FAILING.invalid_for("unknown")

    def test_combined_lists_each_row_once_with_the_checks_it_failed(self) -> None:
        rows = FAILING.combined()

        assert rows.to_pylist() == [
            {
                "Licence No.": None,
                "Ward": 25,
                "failed_checks": ["not_null:Licence No."],
            },
            {"Licence No.": "B02-3", "Ward": None, "failed_checks": ["not_null:Ward"]},
            {"Licence No.": None, "Ward": 7, "failed_checks": ["not_null:Licence No."]},
        ]
        assert rows.schema.field("Licence No.").type == pa.string_view()
        assert rows.schema.field("failed_checks").type == pa.list_(pa.string())

    def test_combined_avoids_clashing_with_a_failed_checks_column(self) -> None:
        rows = pa.table({"failed_checks": ["x"], "_failed_checks": ["y"]})
        failing = FailingRows(rows, {"c": pa.array([0], pa.int32())})

        assert failing.combined().column_names == [
            "failed_checks",
            "_failed_checks",
            "__failed_checks",
        ]

    def test_for_check_returns_the_checks_rows_by_id_or_rule(self) -> None:
        by_id = FAILING.for_check("not_null:Licence No.")
        by_rule = FAILING.for_check(RuleLike("not_null:Licence No."))

        assert by_id.to_pylist() == [
            {"Licence No.": None, "Ward": 25},
            {"Licence No.": None, "Ward": 7},
        ]
        assert by_rule.equals(by_id)
        assert by_id.schema == ROWS.schema

    def test_check_without_failures_returns_an_empty_table(self) -> None:
        rows = FAILING.for_check("no_failures")

        assert rows.num_rows == 0
        assert rows.schema == ROWS.schema

    def test_unknown_check_raises_key_error_listing_captured_checks(self) -> None:
        with pytest.raises(
            KeyError, match="no failing rows were captured for check 'x'"
        ) as excinfo:
            FAILING.for_check("x")

        assert "'not_null:Licence No.', 'not_null:Ward', 'no_failures'" in str(
            excinfo.value
        )

    def test_check_ids_keep_order(self) -> None:
        assert FAILING.check_ids == (
            "not_null:Licence No.",
            "not_null:Ward",
            "no_failures",
        )

    def test_none_has_no_rows_and_no_checks(self) -> None:
        none = FailingRows.none()

        assert none.check_ids == ()
        assert none.combined().num_rows == 0

    def test_no_failing_rows_is_an_empty_table_without_indices(self) -> None:
        none = FailingRows.none()

        assert none.rows.num_rows == 0
        assert dict(none.indices) == {}


class TestInMemoryRows:
    def test_counts_each_conditions_rows_and_gives_them_back(self) -> None:
        rows = FailingRows(
            rows=pa.table({"n": [1, 2]}),
            indices={"low": pa.array([0, 1]), "none": pa.array([], pa.int64())},
        )

        captured = InMemoryRows(rows)

        assert captured.counts == {"low": 2, "none": 0}
        assert captured.materialize() is rows
