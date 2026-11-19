"""Snowflake tables, described without connecting."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from quollara.core.delivery import DeliveryKind
from quollara.core.sql import SqlRelation, SqlWhere
from quollara.sources._extras import require


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value or len(value) > 255:
        raise ValueError("identifiers must have 1 to 255 characters, without NUL")
    return value


class Snowflake:
    """A Snowflake account, whose tables are checked where they are.

    Each run reads its table at one moment through Time Travel: the first
    query pins it, and every query of the run reads the table as it was
    then, whatever is loaded meanwhile; nothing is copied. Quollara takes no
    password or key of its own: it connects as the Snowflake CLI does, with
    a connection from ``~/.snowflake/connections.toml``.
    """

    def __init__(
        self,
        connection_name: str | None = None,
        *,
        connect: Callable[[], Any] | None = None,
        timeout: int = 300,
    ) -> None:
        """Describes access without connecting.

        Args:
            connection_name: A connection in ``~/.snowflake/connections.toml``;
                the default connection if None.
            connect: Instead, a function returning a new
                ``snowflake.connector`` connection for each run, with a
                warehouse; the run closes it.
            timeout: Positive time limit in seconds for each statement.

        Raises:
            MissingDependencyError: If ``quollara[snowflake]`` is not installed.
            TypeError: If ``connect`` is not callable.
            ValueError: If both a connection name and ``connect`` are given,
                or the timeout is not a positive integer.
        """
        require("snowflake.connector", "snowflake", "Snowflake tables")
        if connect is not None and connection_name is not None:
            raise ValueError("give connection_name or connect, not both")
        if connect is not None and not callable(connect):
            raise TypeError("connect must return a new Snowflake connection")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("timeout must be a positive integer")
        self.connection_name = connection_name
        self._connect = connect
        self.timeout = timeout

    def __repr__(self) -> str:
        shown = "" if self.connection_name is None else repr(self.connection_name)
        return f"Snowflake({shown})"

    def table(
        self,
        table: str,
        *,
        database: str | None = None,
        schema: str | None = None,
        name: str | None = None,
        order_by: Sequence[str] = (),
    ) -> SnowflakeTable:
        """Selects a table without reading it.

        Names are as the catalog keeps them: a name created without quotes is
        kept in capitals, as ``ORDERS``.

        Args:
            table: The table's name.
            database: Its database; the connection's by default.
            schema: Its schema; the connection's by default.
            name: Its name in results; the table's name by default.
            order_by: Columns that order failing rows, such as a unique key.

        Raises:
            ValueError: If a name is empty or holds NUL.
            TypeError: If ``order_by`` is text rather than a sequence.
        """
        _identifier(table)
        for part in (database, schema):
            if part is not None:
                _identifier(part)
        if name == "":
            raise ValueError("dataset name must be non-empty")
        if isinstance(order_by, str):
            raise TypeError("order_by must be a sequence of column names")
        order = tuple(_identifier(column) for column in order_by)
        return SnowflakeTable(self, database, schema, table, name or table, order)


@dataclass(frozen=True, eq=False)
class SnowflakeTable:
    """A Snowflake table whose rows stay in Snowflake when checked.

    Attributes:
        source: How to connect.
        database: Its database, or None for the connection's.
        schema: Its schema, or None for the connection's.
        table_name: Its name.
        name: Its name in results.
        order_by: Columns that order failing rows.
    """

    source: Snowflake
    database: str | None
    schema: str | None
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
        return "snowflake"

    def open_sql(
        self, where: SqlWhere | None = None
    ) -> AbstractContextManager[SqlRelation]:
        """Pins the read through Time Travel on entry; closes it on exit.

        Args:
            where: Makes the condition that selects the rows to read.
        """
        from quollara.sources.snowflake._client import open_table

        return open_table(self, where)
