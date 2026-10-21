"""Datasets for tests of how runtimes and runs read data."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from quollara.core.dataset import Snapshot
from quollara.sources import InMemory


class CountingDataset:
    """In-memory dataset that counts the snapshots taken of it."""

    def __init__(self, data: Mapping[str, list[Any]]) -> None:
        self._data = InMemory(data, name="counted")
        self.snapshots = 0

    @property
    def name(self) -> str:
        return self._data.name

    def snapshot(self) -> Snapshot:
        self.snapshots += 1
        return self._data.snapshot()


class NameOnlyDataset:
    """A dataset offering no way to be read, as a native-only source would."""

    @property
    def name(self) -> str:
        return "orders"


class Letters:
    """A dataset offering its rows as a list, and no snapshot."""

    name = "letters"

    def rows(self) -> list[dict[str, Any]]:
        return [{"a": "x"}, {"a": None}]
