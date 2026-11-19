"""PostgreSQL tables and views, described without connecting."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from quollara.core.delivery import DeliveryKind
from quollara.core.sql import SqlRelation, SqlWhere
from quollara.sources._extras import require


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("identifiers must be non-empty text without NUL")
    return value


class PostgreSQL:
    """A PostgreSQL database, whose tables are checked where they are.

    Each run reads its table inside one read-only ``REPEATABLE READ``
    transaction, so every query of the run sees the same rows, whatever
    other sessions change meanwhile; nothing is copied. PostgreSQL 16 or
    newer is supported. Quollara takes no password of its own: with no
    arguments, it connects as ``psql`` does, from the ``PG*`` environment
    variables, ``~/.pgpass`` and service files.
    """

    def __init__(
        self,
        conninfo: str = "",
        *,
        connect: Callable[[], Any] | None = None,
        timeout: int = 60,
    ) -> None:
        """Describes access without connecting.

        Args:
            conninfo: A libpq connection string or URI, such as
                ``"postgresql://checks@db.internal/sales"``. Settings it leaves
                out come from the environment, as for ``psql``. It is never
                recorded, and never said in an error.
            connect: Instead of ``conninfo``, a function returning a new
                ``psycopg`` connection for each run; the run closes it.
            timeout: Positive time limit in seconds for each statement, and
                for connecting.

        Raises:
            MissingDependencyError: If ``quollara[postgres]`` is not installed.
            TypeError: If ``connect`` is not callable.
            ValueError: If both ``conninfo`` and ``connect`` are given, or the
                timeout is not a positive integer.
        """
        require("psycopg", "postgres", "PostgreSQL tables")
        if connect is not None and conninfo:
            raise ValueError("give conninfo or connect, not both")
        if connect is not None and not callable(connect):
            raise TypeError("connect must return a new psycopg connection")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("timeout must be a positive integer")
        self._conninfo = conninfo
        self._connect = connect
        self.timeout = timeout

    def __repr__(self) -> str:
        return "PostgreSQL(...)"

    def table(
        self,
        table: str,
        *,
        schema: str = "public",
        name: str | None = None,
        order_by: Sequence[str] = (),
    ) -> PostgreSQLTable:
        """Selects a table or view without reading it.

        Args:
            table: The table's name, as it is in the catalog: exact, with
                any capitals or punctuation, never quoted.
            schema: Its schema's name, as it is in the catalog.
            name: Its name in results; ``schema.table`` by default.
            order_by: Columns that order failing rows, such as a unique key,
                so that samples repeat from run to run.

        Raises:
            ValueError: If a name is empty or holds NUL.
            TypeError: If ``order_by`` is text rather than a sequence.
        """
        _identifier(table)
        _identifier(schema)
        if name == "":
            raise ValueError("dataset name must be non-empty")
        if isinstance(order_by, str):
            raise TypeError("order_by must be a sequence of column names")
        order = tuple(_identifier(column) for column in order_by)
        return PostgreSQLTable(self, schema, table, name or f"{schema}.{table}", order)


@dataclass(frozen=True, eq=False)
class PostgreSQLTable:
    """A PostgreSQL table or view whose rows stay in PostgreSQL when checked.

    Attributes:
        source: How to connect.
        schema_name: The schema's name in the catalog.
        table_name: The table's name in the catalog.
        name: Its name in results.
        order_by: Columns that order failing rows.
    """

    source: PostgreSQL
    schema_name: str
    table_name: str
    name: str
    order_by: tuple[str, ...] = ()

    @property
    def delivery_kind(self) -> DeliveryKind:
        """A table: ``qa.delivery.Table()`` or ``TablePartition()`` finds it."""
        return "table"

    @property
    def dialect(self) -> str:
        """The SQL it offers, known without connecting."""
        return "postgres"

    def open_sql(
        self, where: SqlWhere | None = None
    ) -> AbstractContextManager[SqlRelation]:
        """Holds the read-only transaction on entry; ends it on exit.

        Args:
            where: Makes the condition that selects the rows to read.
        """
        from quollara.sources.postgres._client import open_table

        return open_table(self, where)
