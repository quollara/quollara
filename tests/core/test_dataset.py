from typing import Any

import pytest
from support.datasets import CountingDataset, Letters

from quollara.core.dataset import SnapshotDataset, take_snapshot
from quollara.core.errors import SourceError


class TestSnapshotDataset:
    def test_a_dataset_with_a_snapshot_is_a_snapshot_dataset(self) -> None:
        assert isinstance(CountingDataset({"a": [1]}), SnapshotDataset)
        assert not isinstance(Letters(), SnapshotDataset)


class TestTakeSnapshot:
    @pytest.mark.parametrize(
        ("error", "message"),
        [
            (OSError("disk unavailable"), "disk unavailable"),
            (SourceError("HTTP 404"), "HTTP 404"),
        ],
        ids=["unexpected", "source_error"],
    )
    def test_take_snapshot_names_the_dataset_in_any_failure(
        self, error: Exception, message: str
    ) -> None:
        class Failing:
            name = "orders"

            def snapshot(self) -> Any:
                raise error

        with pytest.raises(SourceError) as excinfo:
            take_snapshot(Failing())

        assert str(excinfo.value) == f"could not read dataset 'orders': {message}"
