"""Contracts between SQL sources and SQL runtimes, without engine imports.

A source holds one stable remote read and runs the queries a runtime sends.
Runtimes build those queries; sources only execute them and report errors.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import pyarrow as pa

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.errors import ExecutionError
from quollara.core.result import SnapshotInfo


class SqlQueryError(ExecutionError):
    """A query was rejected; unrelated queries may still succeed."""


def unused_identifier(stem: str, names: Iterable[str]) -> str:
    """Returns an internal identifier distinct even under case folding.

    Args:
        stem: Desired internal column name.
        names: Existing columns, including user names and other projections.

    Returns:
        The stem with leading underscores added until it is distinct.
    """
    existing = {name.casefold() for name in names}
    while stem.casefold() in existing:
        stem = "_" + stem
    return stem


@dataclass(frozen=True)
class SqlParameter:
    """A typed value bound separately from SQL text.

    Attributes:
        name: Generated parameter name without a placeholder prefix.
        value: Python literal value.
        type: Exact Arrow type used for transport.
    """

    name: str
    value: ir.LiteralValue
    type: pa.DataType


@dataclass(frozen=True)
class SqlQuery:
    """Executable SQL and its parameters, with no client-library objects."""

    text: str
    parameters: tuple[SqlParameter, ...] = ()


class SqlRelation(Protocol):
    """One stable remote read, valid only inside its source context."""

    @property
    def schema(self) -> pa.Schema:
        """Declared source schema, excluding any column the source adds."""
        ...

    @property
    def snapshot(self) -> SnapshotInfo:
        """Provenance of the stable read."""
        ...

    @property
    def source(self) -> SqlQuery:
        """The stable read as a ``FROM`` item, with any parameters it needs.

        Every query reads the same data through it: a table at a point in
        time, a table version, a held transaction's table, or a copy. Its
        parameter names never take the form ``p<number>``, which queries use.
        """
        ...

    @property
    def order(self) -> tuple[str, ...]:
        """Columns that order the rows for evidence, possibly none.

        Without any, the order is arbitrary but fixed within one query.
        """
        ...

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        """Executes SQL and returns plain Python rows.

        Raises:
            SqlQueryError: If this query is rejected.
            ExecutionError: If the service or held read is unavailable.
        """
        ...

    def fetch(self, query: SqlQuery) -> pa.Table:
        """Downloads selected evidence, without changing the held read."""
        ...


type SqlWhere = Callable[[pa.Schema], SqlQuery]
"""Makes the condition that selects the rows to read, from the declared schema.

It returns one SQL condition over the declared columns, for a ``WHERE``
clause, with parameters named ``w<number>``. It raises ``SourceError``, with
a message ready for the result, if the condition cannot be applied.
"""


@runtime_checkable
class SqlDataset(Dataset, Protocol):
    """A dataset offering a remote SQL read rather than a local snapshot."""

    @property
    def dialect(self) -> str:
        """The SQL backend name, available without reading."""
        ...

    def open_sql(
        self, where: SqlWhere | None = None
    ) -> AbstractContextManager[SqlRelation]:
        """Returns a context that establishes and releases one stable read.

        Args:
            where: Makes the condition that selects the rows to read, or None
                for every row. The source calls it once, with the declared
                schema, and lets its ``SourceError`` through unchanged. The
                stable read then holds only the rows where the condition is
                true, and it is applied as the read is made, so that the
                engine reads no other row where it can.
        """
        ...
