from typing import Any

import pytest
from support.datasets import CountingDataset, Letters

from quollara.core.dataset import SnapshotDataset, take_snapshot
from quollara.core.errors import SourceError


class TestSnapshotDataset:
    def test_a_dataset_with_a_snapshot_is_a_snapshot_dataset(self) -> None:
        assert isinstance(CountingDataset({"a": [1]}), SnapshotDataset)
        assert not isinstance(Letters(), SnapshotDataset)


class Failing:
    """A user-written source whose snapshot raises."""

    name = "orders"

    def __init__(self, error: Exception) -> None:
        self.error = error

    def snapshot(self) -> Any:
        raise self.error


class TestTakeSnapshot:
    def test_a_sources_own_error_is_raised_unchanged(self) -> None:
        error = SourceError("HTTP 404")

        with pytest.raises(SourceError) as excinfo:
            take_snapshot(Failing(error))

        assert excinfo.value is error

    def test_an_unexpected_error_names_only_who_raised_what(self) -> None:
        error = OSError("disk unavailable")

        with pytest.raises(SourceError) as excinfo:
            take_snapshot(Failing(error))

        assert str(excinfo.value) == "Failing raised OSError"
        assert excinfo.value.__cause__ is error
