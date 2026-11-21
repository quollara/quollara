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
from quollara.core.result import SourceInfo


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
    """

    table: pa.Table
    info: SourceInfo
    declared: Mapping[str, Declared] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Copies ``declared``.

        Raises:
            TypeError: If a declared column is not a text column of the table.
        """
        declared = check_declared(self.table.schema, self.declared)
        object.__setattr__(self, "declared", MappingProxyType(declared))

    @property
    def schema(self) -> pa.Schema:
        """The table's schema, with each declared column of its declared type."""
        return typed_schema(self.table.schema, self.declared)


FROM_TEXT = b"quollara:from_text"
"""Field metadata of a column read from text, such as a CSV's typed column:
its missing-value markers can be text, compared before it is read."""


def typed_schema(schema: pa.Schema, declared: Mapping[str, Declared]) -> pa.Schema:
    """Returns a schema with each declared column of its declared type.

    Each declared column's field carries :data:`FROM_TEXT` in its metadata.

    Args:
        schema: The schema of the table as read.
        declared: The columns read as text, with how each is read.

    Returns:
        The schema checks are typed against.
    """
    fields = [
        _from_text(field.with_type(declared[field.name].type))
        if field.name in declared
        else field
        for field in schema
    ]
    metadata: Any = schema.metadata
    return pa.schema(fields, metadata=metadata)


def _from_text(field: pa.Field[pa.DataType]) -> pa.Field[pa.DataType]:
    metadata: dict[bytes | str, bytes | str] = {FROM_TEXT: b"1"}
    for key, value in (field.metadata or {}).items():
        metadata[key] = value
    return field.with_metadata(metadata)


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
