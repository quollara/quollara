import pyarrow as pa
import pytest
from support.results import a_run

from quollara.core.export import FailingRows
from quollara.export import Memory

FAILING = FailingRows(
    rows=pa.table({"Ward": [25, None]}),
    indices={"not_null:Ward": pa.array([1], pa.int32())},
)


@pytest.fixture
def memory() -> Memory:
    destination = Memory(limit=10)
    destination.receive(a_run("run-1"), FAILING)
    return destination


class TestMemory:
    def test_reads_back_what_the_run_exported(self, memory: Memory) -> None:
        assert memory.all().equals(FAILING.combined())
        assert memory.for_check("not_null:Ward").equals(
            FAILING.for_check("not_null:Ward")
        )
        assert memory.check_ids == ("not_null:Ward",)
        assert memory.run_id == "run-1"

    def test_receiving_again_replaces_the_rows(self, memory: Memory) -> None:
        memory.receive(a_run("run-2"), FailingRows.none())

        assert memory.run_id == "run-2"
        assert memory.check_ids == ()
        assert memory.all().num_rows == 0

    def test_reading_before_any_run_raises_lookup_error(self) -> None:
        memory = Memory()

        with pytest.raises(LookupError, match="pass this destination to"):
            memory.all()
        with pytest.raises(LookupError, match="pass this destination to"):
            memory.for_check("not_null:Ward")
        assert memory.check_ids == ()
        assert memory.run_id is None

    def test_location_and_limit(self) -> None:
        assert Memory().location == "memory"
        assert Memory().limit is None
        assert Memory(limit=5).limit == 5

    def test_negative_limit_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="must not be negative"):
            Memory(limit=-1)
