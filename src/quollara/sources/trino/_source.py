"""Lazy relation selection and dedicated Trino connection ownership."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from quollara.core.sql import SqlRelation


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("identifiers must be non-empty strings without NUL")
    return value


class Trino:
    """Access existing Trino tables or views through a server-side working copy.

    The caller supplies a configured connection factory and an existing writable
    working schema. Quollara creates and drops only its uniquely named working
    tables. It does not configure catalogs, upload inputs, or execute locally.
    Each read copies every source row and column into the working table; this
    requires data transfer and storage within the server environment. Ordering
    the copy can also require a sort.
    """

    def __init__(
        self,
        *,
        connect: Callable[[], Any],
        working_catalog: str,
        working_schema: str,
        timeout: int = 60,
    ) -> None:
        """Describe access without connecting or authenticating.

        Args:
            connect: Factory returning a new trino.dbapi connection in autocommit
                mode per read. Ownership transfers to Quollara. Configure TLS,
                authentication and HTTP request timeouts in this factory.
            working_catalog: Existing catalog supporting lossless CREATE TABLE AS
                and sufficient capacity for a complete data copy.
            working_schema: Existing schema with create, read and drop permission.
                Quollara does not create the catalog or schema if either is absent.
            timeout: Positive server-side maximum duration in seconds per query.

        Raises:
            TypeError: If connect is not callable.
            ValueError: If a working-location identifier or timeout is invalid.
        """
        if not callable(connect):
            raise TypeError("connect must be a dedicated-connection factory")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("timeout must be a positive integer")
        self._connect = connect
        self.working_catalog = _identifier(working_catalog)
        self.working_schema = _identifier(working_schema)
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
    def dialect(self) -> str:
        """Backend capability, available without reading."""
        return "trino"

    def open_sql(self) -> AbstractContextManager[SqlRelation]:
        """Acquire a working copy on entry, then drop it and close on exit."""
        from quollara.sources.trino._client import open_table

        return open_table(self)
