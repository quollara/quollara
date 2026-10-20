"""The dataset contract between sources and the runner."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import pyarrow as pa

from quollara.core.result import SnapshotInfo


@dataclass(frozen=True, slots=True, eq=False)
class Snapshot:
    """One complete, verified read of a dataset.

    A run computes every check on one snapshot, so all of its results
    describe the same data, and the result records where that data came from
    and when.

    Attributes:
        table: All of the data, as it was read.
        info: Where the data came from and when, recorded in the run result.
    """

    table: pa.Table
    info: SnapshotInfo


class Dataset(Protocol):
    """A tabular dataset that a run takes a snapshot of.

    Sources implement this protocol. The runner takes one snapshot per run
    and hands its table to a runtime, so sources and runtimes never depend on
    each other.
    """

    @property
    def name(self) -> str:
        """Human-readable dataset name, used in results and reports."""
        ...

    def snapshot(self) -> Snapshot:
        """Reads all of the data now, verifies it, and records its provenance.

        Each call takes a new snapshot of the data as it is at that moment. A
        source that cannot read the data completely raises rather than return
        part of it.

        Returns:
            The complete data, with where it came from and when.

        Raises:
            SourceError: If the data cannot be read completely. The message
                describes the problem; the runner adds the dataset's name.
        """
        ...
