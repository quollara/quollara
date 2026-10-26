"""Trino driver boundary for working-copy acquisition and result transfer."""

from __future__ import annotations

import re
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pyarrow as pa

from quollara.core.errors import ExecutionError, SourceError
from quollara.core.result import SnapshotInfo
from quollara.core.sql import SqlQuery, SqlQueryError, SqlRelation, unused_identifier
from quollara.sources.trino._schema import declared_schema, python_value
from quollara.sources.trino._source import TrinoTable


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _table(path: tuple[str, ...]) -> str:
    return ".".join(map(_quote, path))


def _bind(query: SqlQuery) -> tuple[str, list[Any]]:
    # The compiler uses named placeholders, including inside repeated lambda
    # bodies. Expand each occurrence to positional DB-API bindings. Quoted SQL
    # identifiers and string literals must never be rewritten.
    parameters = {p.name: p.value for p in query.parameters}
    values: list[Any] = []

    def replace(match: re.Match[str]) -> str:
        name = match[1]
        if name is None:
            return match[0]
        value = parameters[name]
        if isinstance(value, datetime) and value.utcoffset() is not None:
            value = value.astimezone(UTC)
        values.append(value)
        return "?"

    sql = re.sub(
        r""""(?:""|[^"])*"|'(?:''|[^'])*'|:([A-Za-z_]\w*)""", replace, query.text
    )
    return sql, values


def _execute(connection: Any, query: SqlQuery) -> tuple[list[Any], list[list[Any]]]:
    from trino.exceptions import TrinoDataError, TrinoUserError

    cursor = connection.cursor()
    try:
        sql, values = _bind(query)
        cursor.execute(sql, values) if values else cursor.execute(sql)
        rows = cursor.fetchall()  # Also waits for CTAS/DDL to finish completely.
        return list(cursor.description or []), rows
    except TrinoUserError as exc:
        # A lost held table is a run failure, not an unsupported metric.
        name = exc.error_name
        if name in {"TABLE_NOT_FOUND", "CATALOG_NOT_FOUND", "SCHEMA_NOT_FOUND"}:
            raise ExecutionError(f"trino read is unavailable ({name})") from exc
        raise SqlQueryError(f"trino rejected expression ({name})") from exc
    except (TrinoDataError, ValueError, OverflowError) as exc:
        raise SqlQueryError(
            f"trino result cannot be represented exactly ({type(exc).__name__})"
        ) from exc
    except Exception as exc:
        # Never include connection details, SQL text, or data in diagnostics.
        raise ExecutionError(f"trino query failed ({type(exc).__name__})") from exc
    finally:
        # Closing cancels outstanding queries, including a failed acquisition.
        failed = sys.exception() is not None
        try:
            cursor.close()
        except Exception as exc:
            if not failed:
                raise ExecutionError("could not close Trino query") from exc


class _Relation:
    def __init__(
        self,
        connection: Any,
        table: tuple[str, ...],
        row_id: str,
        schema: pa.Schema,
        snapshot: SnapshotInfo,
    ) -> None:
        self.connection = connection
        self.table = table
        self.row_id = row_id
        self.schema = schema
        self.snapshot = snapshot
        self.active = True

    def _execute(self, query: SqlQuery) -> tuple[list[Any], list[list[Any]]]:
        if not self.active:
            raise ExecutionError("Trino read has been released")
        return _execute(self.connection, query)

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        columns, rows = self._execute(query)
        names = [column[0] for column in columns]
        return [dict(zip(names, row, strict=True)) for row in rows]

    def fetch(self, query: SqlQuery) -> pa.Table:
        unsupported = [
            field.name
            for field in self.schema
            if field.metadata and b"quollara:unsupported" in field.metadata
        ]
        if unsupported:
            raise ExecutionError(
                f"cannot export unsupported Trino types: {unsupported}"
            )
        columns, rows = self._execute(query)
        downloaded = declared_schema(columns)
        fields = [
            self.schema.field(field.name) if field.name in self.schema.names else field
            for field in downloaded
        ]
        return pa.Table.from_pylist(
            [
                {
                    field.name: python_value(value, field.type)
                    for field, value in zip(fields, row, strict=True)
                }
                for row in rows
            ],
            schema=pa.schema(fields),
        )


def _describe(connection: Any, path: tuple[str, ...]) -> list[Any]:
    return _execute(connection, SqlQuery(f"SELECT * FROM {_table(path)} LIMIT 0"))[0]


@contextmanager
def open_table(dataset: TrinoTable) -> Iterator[SqlRelation]:
    """Hold one complete, server-side working copy with fixed row identities.

    Args:
        dataset: Existing relation and dedicated connection configuration.

    Yields:
        A stable remote relation until the context exits. Input connector
        consistency applies during acquisition; no cross-catalog atomic snapshot
        is claimed. Working tables are ordinary tables, explicitly dropped here.

    Raises:
        SourceError: If connection, metadata, permissions or acquisition fails.
        ExecutionError: If releasing owned resources fails after a successful run.
    """
    try:
        from trino.transaction import IsolationLevel
    except ImportError as exc:
        raise SourceError("install quollara[trino] to read Trino relations") from exc
    connection = relation = None
    held: tuple[str, ...] | None = None
    try:
        try:
            source = dataset.source
            connection = source._connect()
            if connection.isolation_level != IsolationLevel.AUTOCOMMIT:
                raise SourceError("Trino connection factory must use autocommit")
            _execute(connection, SqlQuery("SET TIME ZONE 'UTC'"))
            _execute(
                connection,
                SqlQuery(f"SET SESSION query_max_run_time = '{source.timeout}s'"),
            )
            _, version_rows = _execute(connection, SqlQuery("SELECT version()"))
            before = _describe(connection, dataset.path)
            schema = declared_schema(before)
            unknown = set(dataset.order_by) - set(schema.names)
            if unknown:
                raise SourceError(f"order_by columns not found: {sorted(unknown)}")
            row_id = unused_identifier("_quollara_row_id", schema.names)
            held = (
                source.working_catalog,
                source.working_schema,
                "_quollara_read_" + uuid.uuid4().hex,
            )
            order = ", ".join(_quote(name) for name in dataset.order_by)
            over = f"ORDER BY {order}" if order else ""
            # TODO: support pinned Iceberg/Delta snapshots when their configured
            # connectors can provide a stable read and repeatable row identities.
            _execute(
                connection,
                SqlQuery(
                    f"CREATE TABLE {_table(held)} AS SELECT "
                    f"row_number() OVER ({over}) AS {_quote(row_id)}, source.* "
                    f"FROM {_table(dataset.path)} AS source"
                ),
            )
            copied = declared_schema(_describe(connection, held)).remove(0)
            after = declared_schema(_describe(connection, dataset.path))
            if not schema.equals(after, check_metadata=True):
                raise SourceError("Trino source metadata changed during acquisition")
            if not schema.equals(copied, check_metadata=True):
                raise SourceError("Trino working catalog changed source column types")
            snapshot = SnapshotInfo(
                source="trino://" + "/".join(dataset.path),
                taken_at=datetime.now(UTC),
                details={
                    "consistency": "materialized working copy; input connector "
                    "consistency applies during acquisition",
                    "ordering": ", ".join(dataset.order_by)
                    or "run-local arbitrary order",
                    "trino_version": str(version_rows[0][0]),
                    "working_table": ".".join(held),
                },
            )
            relation = _Relation(connection, held, row_id, schema, snapshot)
        except SourceError:
            raise
        except Exception as exc:
            raise SourceError(
                f"could not read dataset {dataset.name!r}: Trino acquisition failed "
                f"({type(exc).__name__}); verify connectivity, permissions and types"
            ) from exc
        yield relation
    finally:
        failed = sys.exception() is not None
        if relation is not None:
            relation.active = False
        cleanup_error = None
        if connection is not None:
            if held is not None:
                try:
                    _execute(
                        connection, SqlQuery(f"DROP TABLE IF EXISTS {_table(held)}")
                    )
                except Exception as exc:
                    cleanup_error = exc
            try:
                connection.close()
            except Exception as exc:
                cleanup_error = cleanup_error or exc
            if cleanup_error is not None and not failed:
                raise ExecutionError(
                    "could not release Trino working copy"
                ) from cleanup_error
