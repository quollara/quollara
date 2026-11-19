"""Lazy SQL Server table handles and dedicated connection ownership."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from quollara.core.delivery import DeliveryKind
from quollara.core.sql import SqlRelation, SqlWhere
from quollara.sources._extras import require


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 128 or "\x00" in value:
        raise ValueError("identifiers must contain 1 to 128 characters without NUL")
    return value


class SQLServer:
    """Describe native SQL Server access without connecting.

    Each read owns a dedicated connection and temporary table. The database
    must enable ALLOW_SNAPSHOT_ISOLATION. SQL Server 2019 and 2022 are supported;
    input upload and automatic local execution are not provided.
    """

    def __init__(
        self,
        *,
        connection_string: str | None = None,
        connect: Callable[[], Any] | None = None,
        timeout: int = 60,
    ) -> None:
        """Configure a connection string or a dedicated-connection factory.

        Args:
            connection_string: Microsoft driver connection string. Never placed
                in provenance or error messages.
            connect: Factory returning a new mssql-python connection per read.
                Ownership transfers to the source, which closes it on exit.
            timeout: Positive login and statement timeout in seconds. A factory
                manages its own login timeout.

        Raises:
            MissingDependencyError: If ``quollara[sqlserver]`` is not installed.
            ValueError: If exactly one access method or a valid timeout is absent.
        """
        require("mssql_python", "sqlserver", "SQL Server tables")
        if bool(connection_string) == (connect is not None):
            raise ValueError("provide exactly one of connection_string or connect")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("timeout must be a positive integer")
        self._connection_string = connection_string
        self._connect = connect
        self.timeout = timeout

    def table(
        self,
        table: str,
        *,
        schema: str = "dbo",
        name: str | None = None,
        order_by: Sequence[str] = (),
    ) -> SQLServerTable:
        """Select a native table in the connection's database without reading.

        Args:
            table: Literal table name, including any punctuation.
            schema: Literal schema name.
            name: Display name; defaults to schema.table.
            order_by: Source columns defining evidence order. Use a unique key
                for repeatable samples. Ties have unspecified relative order.

        Returns:
            A dataset exposing the sqlserver SQL capability.

        Raises:
            ValueError: If an identifier or name is invalid.
            TypeError: If ordering is a string rather than a sequence.
        """
        _identifier(table)
        _identifier(schema)
        if name == "":
            raise ValueError("dataset name must be non-empty")
        if isinstance(order_by, str):
            raise TypeError("order_by must be a sequence of column names")
        order = tuple(_identifier(column) for column in order_by)
        return SQLServerTable(self, schema, table, name or f"{schema}.{table}", order)


@dataclass(frozen=True, eq=False)
class SQLServerTable:
    """A lazy native table whose rows stay in SQL Server during checking.

    Attributes:
        source: Connection configuration and ownership.
        schema_name: Literal SQL schema name.
        table_name: Literal table name.
        name: Display name in results.
        order_by: Columns used to assign stable row identities once per read.
    """

    source: SQLServer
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
        """Backend capability, available without reading."""
        return "sqlserver"

    def open_sql(
        self, where: SqlWhere | None = None
    ) -> AbstractContextManager[SqlRelation]:
        """Hold a snapshot transaction on entry; end it and close on exit.

        Args:
            where: Makes the condition that selects the rows to read. The
                Unicode check and every query read only those rows.
        """
        from quollara.sources.sqlserver._client import open_table

        return open_table(self, where)
