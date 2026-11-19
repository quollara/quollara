"""Lazy native table handles; client access starts only on context entry."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from quollara.core.delivery import DeliveryKind
from quollara.core.sql import SqlRelation, SqlWhere
from quollara.sources._extras import require


class BigQuery:
    """Access native tables using Application Default Credentials or a client.

    Needs the optional ``quollara[bigquery]`` install. Construction and table
    selection perform no authentication or network access. This source offers
    no local snapshot or upload fallback.
    """

    def __init__(
        self,
        *,
        project: str | None = None,
        location: str | None = None,
        client: Any = None,
        maximum_bytes_billed: int = 1024**3,
        timeout: float = 60,
    ) -> None:
        """Describes how remote reads access and bound BigQuery jobs.

        Args:
            project: Project where query jobs execute and are billed.
            location: BigQuery processing location, such as ``US``.
            client: Optional configured Google BigQuery client, owned by the
                caller. Otherwise a client is created and closed per read.
            maximum_bytes_billed: Positive per-job cap, one GiB by default.
            timeout: Positive finite timeout in seconds for jobs and requests.

        Raises:
            MissingDependencyError: If ``quollara[bigquery]`` is not installed.
            ValueError: If the cap or timeout is invalid.
        """
        require("google.cloud.bigquery", "bigquery", "BigQuery tables")
        if isinstance(maximum_bytes_billed, bool) or maximum_bytes_billed <= 0:
            raise ValueError("maximum_bytes_billed must be a positive integer")
        if not isinstance(maximum_bytes_billed, int):
            raise ValueError("maximum_bytes_billed must be a positive integer")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        self.project = project
        self.location = location
        self.client = client
        self.maximum_bytes_billed = maximum_bytes_billed
        self.timeout = timeout

    def table(
        self, table_id: str, *, name: str | None = None, order_by: Sequence[str] = ()
    ) -> BigQueryTable:
        """Describes a fully qualified native table without reading it.

        Args:
            table_id: ``project.dataset.table``, without SQL or decorators.
            name: Human-readable name; defaults to the table ID.
            order_by: Source columns defining evidence order. With no order,
                identity is stable within a run only. Equal ordering keys have
                unspecified relative order; use a unique key for repeatability.

        Returns:
            A dataset accepted by ``BigQueryRuntime``.

        Raises:
            ValueError: If the identifier, name, or ordering is invalid.
            TypeError: If ordering is one string instead of column names.
        """
        parts = table_id.split(".")
        if (
            len(parts) != 3
            or not re.fullmatch(r"[a-z][a-z0-9-]+", parts[0])
            or any(not re.fullmatch(r"[\w-]+", part) for part in parts[1:])
        ):
            raise ValueError("table_id must be a fully qualified project.dataset.table")
        if name == "":
            raise ValueError("dataset name must be non-empty")
        if isinstance(order_by, str):
            raise TypeError("order_by must be a sequence of column names")
        order = tuple(order_by)
        if any(not isinstance(column, str) or not column for column in order):
            raise ValueError("order_by must hold non-empty column names")
        return BigQueryTable(self, table_id, name or table_id, order)


@dataclass(frozen=True, eq=False)
class BigQueryTable:
    """A native table whose data remains in BigQuery during computation.

    Attributes:
        source: Client access and job settings.
        table_id: Fully qualified source identifier.
        name: Human-readable dataset name.
        order_by: Columns defining run-local evidence ordering.
    """

    source: BigQuery
    table_id: str
    name: str
    order_by: tuple[str, ...] = ()

    @property
    def delivery_kind(self) -> DeliveryKind:
        """A table: ``qa.delivery.Table()`` or ``TablePartition()`` finds it."""
        return "table"

    @property
    def dialect(self) -> str:
        """The backend capability, available without reading."""
        return "bigquery"

    def open_sql(
        self, where: SqlWhere | None = None
    ) -> AbstractContextManager[SqlRelation]:
        """Returns a context that holds a stable read of the table in place.

        Entering validates source metadata and pins data at a server timestamp.
        A concurrent metadata change aborts acquisition rather than guessing
        declared types. Nothing is copied, so leaving holds nothing to release.

        Args:
            where: Makes the condition that selects the rows to read. Every
                query reads the table through it, so BigQuery prunes the
                partitions it rules out, and a table that requires a
                partition filter can be read.
        """
        from quollara.sources.bigquery._client import open_table

        return open_table(self, where)
