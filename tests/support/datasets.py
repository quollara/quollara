"""Datasets for tests of how runtimes and runs read data."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pyarrow as pa

from quollara.core.dataset import Snapshot
from quollara.core.parse import parse_values
from quollara.sources import InMemory


def typed(snapshot: Snapshot) -> pa.Table:
    """The snapshot as checks see it: each declared column read as its type.

    An invalid value is missing here; a run counts it instead.
    """
    table = snapshot.table
    for name, declared in snapshot.declared.items():
        values, _ = parse_values(table[name], declared.type, exact=declared.exact)
        index = table.schema.get_field_index(name)
        table = table.set_column(index, name, values)
    return table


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
