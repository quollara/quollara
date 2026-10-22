from collections.abc import Mapping

import pyarrow as pa
import pytest
from support.results import a_run

import quollara as qa
from quollara.core.export import FailingRowDestination, FailingRows
from quollara.core.result import RunResult
from quollara.export import Destination


class Journal(Destination):
    """A destination that keeps every run it was given, for these tests."""

    def __init__(self, *, limit: int | None = None) -> None:
        super().__init__(limit=limit)
        self.stored: list[FailingRows] = []
        self.results: list[RunResult] = []

    @property
    def location(self) -> str:
        return "journal"

    def _store(self, result: RunResult, failing: FailingRows) -> Mapping[str, str]:
        self.results.append(result)
        self.stored.append(failing)
        return {}

    def _load(self) -> FailingRows:
        return self.stored[-1]


FAILING = FailingRows(
    rows=pa.table({"Ward": [None]}),
    indices={"not_null:Ward": pa.array([0], pa.int32())},
)


class TestDestination:
    def test_a_subclass_satisfies_what_runs_need(self) -> None:
        destination: FailingRowDestination = Journal(limit=3)

        assert destination.location == "journal"
        assert destination.limit == 3

    def test_reading_back_uses_what_the_subclass_loads(self) -> None:
        journal = Journal()

        journal.receive(a_run("run-1"), FAILING)

        assert journal.run_id == "run-1"
        assert journal.check_ids == ("not_null:Ward",)
        assert journal.all().equals(FAILING.combined())
        assert journal.for_check("not_null:Ward").equals(
            FAILING.for_check("not_null:Ward")
        )

    def test_a_failed_store_keeps_the_previous_run(self) -> None:
        class Unwritable(Journal):
            def _store(
                self, result: RunResult, failing: FailingRows
            ) -> Mapping[str, str]:
                raise OSError("disk full")

        destination = Unwritable()

        with pytest.raises(OSError, match="disk full"):
            destination.receive(a_run("run-1"), FAILING)
        assert destination.run_id is None

    def test_reading_before_any_run_raises_lookup_error(self) -> None:
        with pytest.raises(LookupError, match="pass this destination to"):
            Journal().all()
        assert Journal().check_ids == ()

    def test_negative_limit_is_rejected_for_every_destination(self) -> None:
        with pytest.raises(ValueError, match="must not be negative"):
            Journal(limit=-1)

    def test_a_custom_destination_works_with_run(self) -> None:
        journal = Journal()
        data = qa.sources.InMemory({"Ward": [5, None]}, name="licences")
        suite = qa.Suite("s", dataset=data, checks=[qa.rules.NotNull("Ward")])

        result = qa.run(suite, failing_rows=journal)

        assert result.failing_rows == qa.FailingRowsResult("journal", rows=1)
        assert journal.for_check("not_null:Ward").to_pylist() == [{"Ward": None}]

    def test_a_destination_receives_the_runs_result(self) -> None:
        journal = Journal()
        data = qa.sources.InMemory({"Ward": [5, None]}, name="licences")
        suite = qa.Suite("s", dataset=data, checks=[qa.rules.NotNull("Ward")])

        result = qa.run(suite, failing_rows=journal)

        received = journal.results[-1]
        assert received.run_id == result.run_id
        assert received.snapshot == result.snapshot
        assert received.check("not_null:Ward").exported_rows == 1
        assert received.failing_rows is None
