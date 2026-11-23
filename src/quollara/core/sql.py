"""Contracts between SQL sources and SQL runtimes, without engine imports.

A source holds one stable remote read and runs the queries a runtime sends.
Runtimes build those queries; sources only execute them and report errors.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import pyarrow as pa

from quollara.core import ir
from quollara.core.dataset import Dataset, read_error
from quollara.core.errors import ExecutionError, QuollaraError
from quollara.core.result import SourceInfo
from quollara.core.runtime import InvalidValues


class SqlQueryError(ExecutionError):
    """A query was rejected; unrelated queries may still succeed."""


def unused_identifier(stem: str, names: Iterable[str]) -> str:
    """Returns an internal identifier distinct even under case folding.

    Args:
        stem: Desired internal column name.
        names: Existing columns, including user names and other projections.

    Returns:
        The stem if it is distinct; otherwise the stem with the smallest
        number from 2 that makes it so, such as ``_value_2``. A generated
        name stays short however many there are, since engines limit a
        name's length, and PostgreSQL cuts a longer one without an error.
    """
    existing = {name.casefold() for name in names}
    if stem.casefold() not in existing:
        return stem
    number = 2
    while f"{stem}_{number}".casefold() in existing:
        number += 1
    return f"{stem}_{number}"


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


@dataclass(frozen=True, slots=True)
class SqlInvalidValues:
    """A column whose values can be invalid, and how SQL finds them.

    Attributes:
        condition: A SQL condition over the read's columns, never null,
            true on a row where the column's value is invalid.
        values: What a valid value is, as messages say it.
    """

    condition: str
    values: InvalidValues


class SqlRelation(Protocol):
    """One stable remote read, valid only inside its source context."""

    @property
    def schema(self) -> pa.Schema:
        """Declared source schema, excluding any column the source adds."""
        ...

    @property
    def snapshot(self) -> SourceInfo:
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

    @property
    def invalid_values(self) -> Mapping[str, SqlInvalidValues]:
        """The columns whose values can be invalid, by name; usually none.

        A query reading such a value fails on its row, as ``ir.fails``
        says, so the row is invalid for the checks that read it.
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
clause, with parameters named ``w<number>``. It raises ``SourceError``, saying
why, if the condition cannot be applied.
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

        Raises:
            SourceError: On entering, if the read cannot be made. The message
                describes the problem; :func:`open_read` adds the dataset's
                name, so sources leave it out.
            ExecutionError: On exiting, if releasing the read fails.
        """
        ...


@contextmanager
def open_read(
    dataset: SqlDataset, where: SqlWhere | None = None
) -> Iterator[SqlRelation]:
    """Opens a dataset's SQL read, for a runtime that reads in place.

    The counterpart of ``take_snapshot``: any failure to open the read,
    including an unexpected one from a user-written source, is reported the
    same way, so a run can make every check ``NOT_RUN`` with the reason.

    Args:
        dataset: The dataset to read.
        where: Makes the condition that selects the rows to read, or None.

    Yields:
        The held read, until the context exits.

    Raises:
        QuollaraError: If the read cannot be opened: the source's own error,
            or a ``SourceError`` from :func:`read_error` for an unexpected
            one. Errors as the source cleans up are raised unchanged.
    """
    with ExitStack() as stack:
        try:
            relation = stack.enter_context(dataset.open_sql(where))
        except QuollaraError:
            raise
        except Exception as exc:
            raise read_error(dataset, exc) from exc
        yield relation
