"""Lazy relation selection and dedicated Trino connection ownership."""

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
        raise ValueError("identifiers must be non-empty strings without NUL")
    return value


class Trino:
    """Access existing Trino tables or views, read in place where possible.

    Iceberg and Delta Lake tables are read at one table version, pinned when
    the read opens, so nothing is copied. Any other relation, including views,
    has no version to pin: it is copied into a uniquely named table in a
    writable working schema, which is dropped afterwards. Quollara does not
    configure catalogs, upload inputs, or execute locally.
    """

    def __init__(
        self,
        *,
        connect: Callable[[], Any],
        working_catalog: str | None = None,
        working_schema: str | None = None,
        timeout: int = 60,
    ) -> None:
        """Describe access without connecting or authenticating.

        Args:
            connect: Factory returning a new trino.dbapi connection in autocommit
                mode per read. Ownership transfers to Quollara. Configure TLS,
                authentication and HTTP request timeouts in this factory.
            working_catalog: Existing catalog supporting lossless CREATE TABLE AS,
                for relations with no version to pin. Its copy holds every
                column, and every row a suite's ``where=`` selects. Not needed
                for Iceberg and Delta Lake tables.
            working_schema: Existing schema in it with create, read and drop
                permission. Quollara does not create the catalog or schema.
            timeout: Positive server-side maximum duration in seconds per query.

        Raises:
            MissingDependencyError: If ``quollara[trino]`` is not installed.
            TypeError: If connect is not callable.
            ValueError: If a working-location identifier or timeout is invalid,
                or only one of the working catalog and schema is given.
        """
        require("trino", "trino", "Trino tables")
        if not callable(connect):
            raise TypeError("connect must be a dedicated-connection factory")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("timeout must be a positive integer")
        if (working_catalog is None) != (working_schema is None):
            raise ValueError("give both working_catalog and working_schema, or neither")
        self._connect = connect
        self.working_catalog = (
            None if working_catalog is None else _identifier(working_catalog)
        )
        self.working_schema = (
            None if working_schema is None else _identifier(working_schema)
        )
        self.timeout = timeout

    def table(
        self,
        table: str,
        *,
        catalog: str,
        schema: str,
        name: str | None = None,
        order_by: Sequence[str] = (),
    ) -> TrinoTable:
        """Select an exposed table or view without reading its data or metadata.

        Args:
            table: Literal relation name, including punctuation.
            catalog: Literal catalog name configured on the Trino server.
            schema: Literal schema name.
            name: Display name; defaults to catalog.schema.table.
            order_by: Columns defining evidence order. Use a unique key for
                repeatable samples; ties have unspecified relative order.

        Returns:
            A dataset exposing the trino SQL capability.

        Raises:
            ValueError: If a name or identifier is invalid.
            TypeError: If order_by is a string rather than column names.
        """
        path = tuple(_identifier(part) for part in (catalog, schema, table))
        if name is not None and (not isinstance(name, str) or not name):
            raise ValueError("dataset name must be non-empty text")
        if isinstance(order_by, str):
            raise TypeError("order_by must be a sequence of column names")
        return TrinoTable(
            self, path, name or ".".join(path), tuple(map(_identifier, order_by))
        )


@dataclass(frozen=True, eq=False)
class TrinoTable:
    """An existing Trino relation whose data stays remote during computation.

    Attributes:
        source: Connection factory and working-table configuration.
        path: Literal catalog, schema and relation names.
        name: Display name in results.
        order_by: Columns used to assign stable row identities once per read.
    """

    source: Trino
    path: tuple[str, ...]
    name: str
    order_by: tuple[str, ...] = ()

    @property
    def delivery_kind(self) -> DeliveryKind:
        """A table: ``qa.delivery.Table()`` or ``TablePartition()`` finds it."""
        return "table"

    @property
    def dialect(self) -> str:
        """Backend capability, available without reading."""
        return "trino"

    def open_sql(
        self, where: SqlWhere | None = None
    ) -> AbstractContextManager[SqlRelation]:
        """Pin a table version or take a working copy; drop any copy on exit.

        Args:
            where: Makes the condition that selects the rows to read. A
                pinned version is read through it, and a working copy holds
                only the rows it selects.
        """
        from quollara.sources.trino._client import open_table

        return open_table(self, where)
