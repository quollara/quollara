from dataclasses import dataclass

import pyarrow as pa
import pytest

from quollara.core.export import FailingRows
from quollara.export import Memory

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


@pytest.fixture
def memory() -> Memory:
    destination = Memory(limit=10)
    destination.receive("run-1", FAILING)
    return destination


def test_all_lists_each_row_once_with_the_checks_it_failed(memory: Memory) -> None:
    rows = memory.all()

    assert rows.to_pylist() == [
        {"Licence No.": None, "Ward": 25, "failed_checks": ["not_null:Licence No."]},
        {"Licence No.": "B02-3", "Ward": None, "failed_checks": ["not_null:Ward"]},
        {"Licence No.": None, "Ward": 7, "failed_checks": ["not_null:Licence No."]},
    ]
    assert rows.schema.field("Licence No.").type == pa.string_view()
    assert rows.schema.field("failed_checks").type == pa.list_(pa.string())


def test_all_avoids_clashing_with_a_failed_checks_column() -> None:
    rows = pa.table({"failed_checks": ["x"], "_failed_checks": ["y"]})
    memory = Memory()
    memory.receive("run-1", FailingRows(rows, {"c": pa.array([0], pa.int32())}))

    assert memory.all().column_names == [
        "failed_checks",
        "_failed_checks",
        "__failed_checks",
    ]


def test_for_check_returns_the_checks_rows_by_id_or_rule(memory: Memory) -> None:
    by_id = memory.for_check("not_null:Licence No.")
    by_rule = memory.for_check(RuleLike("not_null:Licence No."))

    assert by_id.to_pylist() == [
        {"Licence No.": None, "Ward": 25},
        {"Licence No.": None, "Ward": 7},
    ]
    assert by_rule.equals(by_id)
    assert by_id.schema == ROWS.schema


def test_check_without_failures_returns_an_empty_table(memory: Memory) -> None:
    rows = memory.for_check("no_failures")

    assert rows.num_rows == 0
    assert rows.schema == ROWS.schema


def test_unknown_check_raises_key_error_listing_exported_checks(memory: Memory) -> None:
    with pytest.raises(
        KeyError, match="no failing rows were exported for check 'x'"
    ) as excinfo:
        memory.for_check("x")

    assert "'not_null:Licence No.', 'not_null:Ward', 'no_failures'" in str(
        excinfo.value
    )


def test_check_ids_and_run_id(memory: Memory) -> None:
    assert memory.check_ids == ("not_null:Licence No.", "not_null:Ward", "no_failures")
    assert memory.run_id == "run-1"


def test_receiving_again_replaces_the_rows(memory: Memory) -> None:
    memory.receive("run-2", FailingRows.none())

    assert memory.run_id == "run-2"
    assert memory.check_ids == ()
    assert memory.all().num_rows == 0


def test_reading_before_any_run_raises_lookup_error() -> None:
    memory = Memory()

    with pytest.raises(LookupError, match="pass this destination to"):
        memory.all()
    with pytest.raises(LookupError, match="pass this destination to"):
        memory.for_check("not_null:Ward")
    assert memory.check_ids == ()
    assert memory.run_id is None


def test_name_and_limit() -> None:
    assert Memory().name == "memory"
    assert Memory().limit is None
    assert Memory(limit=5).limit == 5


def test_negative_limit_is_rejected() -> None:
    with pytest.raises(ValueError, match="must not be negative"):
        Memory(limit=-1)
