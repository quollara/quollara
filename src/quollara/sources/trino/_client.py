"""Trino driver boundary for pinned or copied reads, and result transfer."""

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
from quollara.core.sql import (
    SqlParameter,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    SqlWhere,
)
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
        source: SqlQuery,
        order: tuple[str, ...],
        schema: pa.Schema,
        snapshot: SnapshotInfo,
    ) -> None:
        self.connection = connection
        self.source = source
        self.order = order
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


def _rows(relation: str, condition: SqlQuery | None) -> SqlQuery:
    """Selects a relation's rows: those the condition selects, if there is one."""
    if condition is None:
        return SqlQuery(f"SELECT * FROM {relation}")
    return SqlQuery(
        f"SELECT * FROM {relation} WHERE {condition.text}", condition.parameters
    )


def _describe(connection: Any, path: tuple[str, ...]) -> list[Any]:
    return _execute(connection, SqlQuery(f"SELECT * FROM {_table(path)} LIMIT 0"))[0]


def _version(connection: Any, path: tuple[str, ...]) -> tuple[str, int] | None:
    """The connector and current version of an Iceberg or Delta Lake table."""
    catalog, schema, table = path
    _, connectors = _execute(
        connection,
        SqlQuery(
            "SELECT connector_name FROM system.metadata.catalogs "
            "WHERE catalog_name = :catalog",
            (SqlParameter("catalog", catalog, pa.string()),),
        ),
    )
    connector = connectors[0][0] if connectors else None
    if connector not in ("iceberg", "delta_lake"):
        return None
    _, kinds = _execute(
        connection,
        SqlQuery(
            f"SELECT table_type FROM {_quote(catalog)}.information_schema.tables "
            "WHERE table_schema = :schema AND table_name = :table",
            (
                SqlParameter("schema", schema, pa.string()),
                SqlParameter("table", table, pa.string()),
            ),
        ),
    )
    if not kinds or kinds[0][0] != "BASE TABLE":
        return None  # a view has no version of its own
    if connector == "iceberg":
        history = (catalog, schema, f"{table}$snapshots")
        latest = (
            f"SELECT snapshot_id FROM {_table(history)} "
            "ORDER BY committed_at DESC LIMIT 1"
        )
    else:
        history = (catalog, schema, f"{table}$history")
        latest = f"SELECT max(version) FROM {_table(history)}"
    _, rows = _execute(connection, SqlQuery(latest))
    if not rows or rows[0][0] is None:
        return None  # a table never written to has no version yet
    return str(connector), int(rows[0][0])


@contextmanager
def open_table(
    dataset: TrinoTable, where: SqlWhere | None = None
) -> Iterator[SqlRelation]:
    """Hold one stable read: a pinned table version, or a working copy.

    Args:
        dataset: Existing relation and dedicated connection configuration.
        where: Makes the condition that selects the rows to read, or None.

    Yields:
        A stable remote relation until the context exits, holding only the
        rows the condition selects, if there is one. A working copy is an
        ordinary table, made under the connector's own consistency, with no
        atomic snapshot claimed, and dropped here.

    Raises:
        SourceError: If connection, metadata, permissions or acquisition
            fails, or the condition cannot be made.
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
            condition = None if where is None else where(schema)
            version = _version(connection, dataset.path)
            if version is not None:
                connector, number = version
                pinned = f"{_table(dataset.path)} FOR VERSION AS OF {number}"
                read = SqlQuery(pinned)
                if condition is not None:
                    # Read through it, the connector skips the files it rules out.
                    rows = _rows(pinned, condition)
                    read = SqlQuery(f"({rows.text})", rows.parameters)
                consistency = f"{connector} table version {number}"
            else:
                if source.working_catalog is None or source.working_schema is None:
                    raise SourceError(
                        "this relation has no table version to pin; configure "
                        "working_catalog and working_schema for a working copy"
                    )
                held = (
                    source.working_catalog,
                    source.working_schema,
                    "_quollara_read_" + uuid.uuid4().hex,
                )
                # A plain copy is written in parallel: nothing numbers its rows.
                rows = _rows(_table(dataset.path), condition)
                _execute(
                    connection,
                    SqlQuery(
                        f"CREATE TABLE {_table(held)} AS {rows.text}", rows.parameters
                    ),
                )
                copied = declared_schema(_describe(connection, held))
                if not schema.equals(copied, check_metadata=True):
                    raise SourceError(
                        "Trino working catalog changed source column types"
                    )
                read = SqlQuery(_table(held))
                consistency = (
                    "materialized working copy; input connector consistency "
                    "applies during acquisition"
                )
            after = declared_schema(_describe(connection, dataset.path))
            if not schema.equals(after, check_metadata=True):
                raise SourceError("Trino source metadata changed during acquisition")
            details = {
                "consistency": consistency,
                "ordering": ", ".join(dataset.order_by) or "run-local arbitrary order",
                "trino_version": str(version_rows[0][0]),
            }
            if held is not None:
                details["working_table"] = ".".join(held)
            snapshot = SnapshotInfo(
                source="trino://" + "/".join(dataset.path),
                taken_at=datetime.now(UTC),
                details=details,
            )
            relation = _Relation(
                connection, read, tuple(dataset.order_by), schema, snapshot
            )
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
