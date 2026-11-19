"""The dataset contracts between sources, the runner, and runtimes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

import pyarrow as pa

from quollara.core.errors import QuollaraError, SourceError
from quollara.core.format import check_declared
from quollara.core.parse import Declared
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
        declared: The columns the table holds as text, each with the type
            its values are read as. A run checks them as that type, as
            :class:`~quollara.core.ir.Parse` reads them. Copied into an
            immutable mapping.
        untyped: The text columns that have no type of their own, as every
            column of a CSV file the reader was not told the type of. An
            agreed schema can say their types. Never a declared column.
    """

    table: pa.Table
    info: SnapshotInfo
    declared: Mapping[str, Declared] = field(default_factory=dict)
    untyped: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        """Copies ``declared``, and leaves declared columns out of ``untyped``.

        Raises:
            TypeError: If a declared column is not a text column of the table.
            ValueError: If an untyped column is not a column of the table.
        """
        declared = check_declared(self.table.schema, self.declared)
        object.__setattr__(self, "declared", MappingProxyType(declared))
        untyped = frozenset(self.untyped) - declared.keys()
        unknown = untyped - set(self.table.column_names)
        if unknown:
            raise ValueError(f"untyped columns not in the table: {sorted(unknown)}")
        object.__setattr__(self, "untyped", untyped)

    @property
    def schema(self) -> pa.Schema:
        """The table's schema, with each declared column of its declared type."""
        return typed_schema(self.table.schema, self.declared)


def typed_schema(schema: pa.Schema, declared: Mapping[str, Declared]) -> pa.Schema:
    """Returns a schema with each declared column of its declared type.

    Args:
        schema: The schema of the table as read.
        declared: The columns read as text, with how each is read.

    Returns:
        The schema checks are typed against.
    """
    fields = [
        field.with_type(declared[field.name].type) if field.name in declared else field
        for field in schema
    ]
    metadata: Any = schema.metadata
    return pa.schema(fields, metadata=metadata)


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
    reported as a ``SourceError``, so a run can make every check ``NOT_RUN``
    with the reason.

    Args:
        dataset: The dataset to read.

    Returns:
        The dataset's snapshot.

    Raises:
        QuollaraError: If the snapshot cannot be taken: the source's own
            error, or a ``SourceError`` from :func:`read_error`.
    """
    try:
        return dataset.snapshot()
    except QuollaraError:
        raise
    except Exception as exc:
        raise read_error(dataset, exc) from exc


def read_error(dataset: object, error: Exception) -> SourceError:
    """Returns the error for a source whose own code failed unexpectedly.

    Its message names only who raised what, such as ``"MySource raised
    KeyError"``: another error's text can quote the data. Raise it from
    ``error``, so the run records the original as its cause and logs it.

    Args:
        dataset: The dataset whose source failed.
        error: The error it raised.

    Returns:
        The error to raise.
    """
    return SourceError(f"{type(dataset).__name__} raised {type(error).__name__}")
