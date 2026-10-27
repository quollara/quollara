"""The dataset contracts between sources, the runner, and runtimes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import pyarrow as pa

from quollara.core.errors import SourceError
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
    """A named dataset that a suite checks.

    How it is read is up to the runtime that runs the suite. A runtime
    accepts some of the ways a dataset can be read, such as taking a
    snapshot of it (:class:`SnapshotDataset`), and refuses a dataset that
    offers none of them, before reading anything.
    """

    @property
    def name(self) -> str:
        """Human-readable dataset name, used in results and reports."""
        ...


@runtime_checkable
class SnapshotDataset(Dataset, Protocol):
    """A dataset that can be read completely, now, into one snapshot.

    Local and file sources offer this capability. A runtime that reads
    snapshots takes one per run and computes every check on it. Native SQL
    sources can instead offer a remote read through ``core.sql.SqlDataset``;
    sources and runtimes never depend on each other.
    """

    def snapshot(self) -> Snapshot:
        """Reads all of the data now, verifies it, and records its provenance.

        Each call takes a new snapshot of the data as it is at that moment. A
        source that cannot read the data completely raises rather than return
        part of it.

        Returns:
            The complete data, with where it came from and when.

        Raises:
            SourceError: If the data cannot be read completely. The message
                describes the problem; :func:`take_snapshot` adds the
                dataset's name.
        """
        ...


def take_snapshot(dataset: SnapshotDataset) -> Snapshot:
    """Takes a snapshot of a dataset, for a runtime that reads snapshots.

    Any failure, including an unexpected one from a user-written source, is
    reported the same way, so a run can make every check ``ERROR`` with the
    reason.

    Args:
        dataset: The dataset to read.

    Returns:
        The dataset's snapshot.

    Raises:
        SourceError: If the snapshot cannot be taken, with a message naming
            the dataset: ``could not read dataset 'orders': <reason>``.
    """
    try:
        return dataset.snapshot()
    except Exception as exc:
        raise read_error(dataset.name, exc) from exc


def read_error(name: str, reason: object) -> SourceError:
    """Returns the error for a dataset that could not be read.

    Every way of reading reports a failure with it, so each read error names
    its dataset in the same words.

    Args:
        name: The dataset's name.
        reason: What went wrong, such as the source's own error.

    Returns:
        ``SourceError("could not read dataset 'orders': <reason>")``.
    """
    return SourceError(f"could not read dataset {name!r}: {reason}")
