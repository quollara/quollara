"""MySQL tables and views, described without connecting."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit

from quollara.core.delivery import DeliveryKind
from quollara.core.sql import SqlRelation, SqlWhere
from quollara.sources._extras import require


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value or len(value) > 64:
        raise ValueError("identifiers must have 1 to 64 characters, without NUL")
    return value


class MySQL:
    """A MySQL server, whose InnoDB tables are checked where they are.

    Each run reads its table inside one read-only consistent-snapshot
    transaction, so every query of the run sees the same rows, whatever
    other sessions change meanwhile; nothing is copied. MySQL 8.0.17 or
    newer is supported, and 8.4 is tested; MariaDB is not. Quollara takes no
    password of its own: settings the URL leaves out come from the
    ``[client]`` section of ``~/.my.cnf``, as for the ``mysql`` client.
    """

    def __init__(
        self,
        url: str = "",
        *,
        connect: Callable[[], Any] | None = None,
        timeout: int = 60,
    ) -> None:
        """Describes access without connecting.

        Args:
            url: ``mysql://user@host:port/database``; every part may be left
                out. It is never recorded, and never said in an error.
            connect: Instead of ``url``, a function returning a new
                ``pymysql`` connection for each run; the run closes it.
            timeout: Positive time limit in seconds for each statement, and
                for connecting.

        Raises:
            MissingDependencyError: If ``quollara[mysql]`` is not installed.
            TypeError: If ``connect`` is not callable.
            ValueError: If both ``url`` and ``connect`` are given, the URL is
                not a ``mysql://`` URL, or the timeout is not a positive
                integer.
        """
        require("pymysql", "mysql", "MySQL tables")
        if connect is not None and url:
            raise ValueError("give url or connect, not both")
        if connect is not None and not callable(connect):
            raise TypeError("connect must return a new pymysql connection")
        if url and urlsplit(url).scheme != "mysql":
            raise ValueError("url must be a mysql:// URL, as mysql://user@host/db")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("timeout must be a positive integer")
        self._url = url
        self._connect = connect
        self.timeout = timeout

    def __repr__(self) -> str:
        return "MySQL(...)"

    @property
    def _database(self) -> str | None:
        path = unquote(urlsplit(self._url).path).strip("/")
        return path or None

    def table(
        self,
        table: str,
        *,
        database: str | None = None,
        name: str | None = None,
        order_by: Sequence[str] = (),
    ) -> MySQLTable:
        """Selects a table or view without reading it.

        Args:
            table: The table's name, exact, never quoted.
            database: Its database; the URL's by default.
            name: Its name in results; ``database.table`` by default.
            order_by: Columns that order failing rows, such as a unique key.

        Raises:
            ValueError: If a name is invalid, or no database is known.
            TypeError: If ``order_by`` is text rather than a sequence.
        """
        _identifier(table)
        database = database or self._database
        if database is None:
            raise ValueError("give the table's database, here or in the URL")
        _identifier(database)
        if name == "":
            raise ValueError("dataset name must be non-empty")
        if isinstance(order_by, str):
            raise TypeError("order_by must be a sequence of column names")
        order = tuple(_identifier(column) for column in order_by)
        return MySQLTable(self, database, table, name or f"{database}.{table}", order)


@dataclass(frozen=True, eq=False)
class MySQLTable:
    """A MySQL table or view whose rows stay in MySQL when checked.

    Attributes:
        source: How to connect.
        database: Its database.
        table_name: Its name.
        name: Its name in results.
        order_by: Columns that order failing rows.
    """

    source: MySQL
    database: str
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
        return "mysql"

    def open_sql(
        self, where: SqlWhere | None = None
    ) -> AbstractContextManager[SqlRelation]:
        """Holds the consistent-snapshot transaction on entry; ends it on exit.

        Args:
            where: Makes the condition that selects the rows to read.
        """
        from quollara.sources.mysql._client import open_table

        return open_table(self, where)
