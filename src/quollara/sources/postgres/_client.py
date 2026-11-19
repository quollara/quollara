"""The psycopg boundary: one read-only REPEATABLE READ transaction per read."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

import pyarrow as pa

from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
)
from quollara.core.result import Consistency, SnapshotInfo, SourceKind
from quollara.core.sql import SqlQuery, SqlQueryError, SqlRelation, SqlWhere
from quollara.sources._engine import UNMAPPED, Meaning, engine_error
from quollara.sources.postgres._schema import AS_TEXT, declared_schema
from quollara.sources.postgres._source import PostgreSQLTable

_MIN_VERSION = 160000
"""PostgreSQL 16, the first with ``pg_input_is_valid``."""

PLACEHOLDER = "\x01"
"""Marks a parameter's name in SQL text: ``\\x01p0\\x01``, sent as ``$1``."""

_PARAMETER = re.compile(r"\x01([A-Za-z0-9_]+)\x01")


def quote(name: str) -> str:
    """Quotes an identifier exactly, including capitals and quotes."""
    return '"' + name.replace('"', '""') + '"'


def _text(value: Any) -> str | None:
    """A literal's value as text, which the dialect casts to its type."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value != value:
            return "NaN"
        if value in (float("inf"), float("-inf")):
            return "Infinity" if value > 0 else "-Infinity"
        return repr(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _execute(connection: Any, query: SqlQuery) -> list[dict[str, Any]]:
    """Runs a query with its parameters bound by the server, as ``$1``."""
    positions: dict[str, int] = {}
    values: list[str | None] = []
    for parameter in query.parameters:
        positions[parameter.name] = len(values) + 1
        values.append(_text(parameter.value))
    text = _PARAMETER.sub(lambda m: f"${positions[m.group(1)]}", query.text)
    with connection.cursor() as cursor:
        cursor.execute(text, values or None, prepare=False)
        if cursor.description is None:
            return []
        names = [column.name for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


# What PostgreSQL's SQLSTATE classes and codes mean. Its message is never
# said: it can quote the data.
_STATES = {
    "42P01": Meaning(ErrorType.NOT_FOUND, "could not find the table"),
    "42703": Meaning(ErrorType.NOT_FOUND, "could not find a column"),
    "3F000": Meaning(ErrorType.NOT_FOUND, "could not find the schema"),
    "3D000": Meaning(ErrorType.NOT_FOUND, "could not find the database"),
    "42501": Meaning(
        ErrorType.PERMISSION_DENIED,
        "denied the read",
        "Grant SELECT on the table, and USAGE on its schema.",
    ),
    "28000": Meaning(ErrorType.PERMISSION_DENIED, "refused the login"),
    "28P01": Meaning(
        ErrorType.PERMISSION_DENIED,
        "refused the password",
        "Check the password in the connection string, PGPASSWORD or ~/.pgpass.",
    ),
    "57014": Meaning(ErrorType.TIMED_OUT, "stopped the query at the time limit"),
    "55P03": Meaning(
        ErrorType.TIMED_OUT, "could not lock the table within the time limit"
    ),
    "40001": Meaning(
        ErrorType.UNAVAILABLE, "ended the read in a conflict with another session"
    ),
    "40P01": Meaning(ErrorType.UNAVAILABLE, "ended the read to resolve a deadlock"),
    "53300": Meaning(ErrorType.LIMIT_EXCEEDED, "has too many connections"),
    "57P01": Meaning(ErrorType.UNAVAILABLE, "is shutting down"),
}
_CLASSES = {
    "08": Meaning(ErrorType.UNAVAILABLE, "lost the connection"),
    "53": Meaning(ErrorType.LIMIT_EXCEEDED, "ran out of resources"),
    "54": Meaning(ErrorType.LIMIT_EXCEEDED, "reached a limit"),
}


def _failure(
    exc: BaseException, error: type[QuollaraError] = ExecutionError
) -> QuollaraError:
    """Says what went wrong in PostgreSQL by its SQLSTATE, never its message."""
    state = getattr(exc, "sqlstate", None)
    meaning = UNMAPPED
    if state is not None:
        meaning = _STATES.get(state) or _CLASSES.get(state[:2], UNMAPPED)
    elif _is_connection_error(exc):
        meaning = _refusal(str(exc))
    return engine_error("PostgreSQL", state, meaning, exc, error=error)


def _is_connection_error(exc: BaseException) -> bool:
    import psycopg

    return isinstance(exc, psycopg.OperationalError)


# A connection that fails has no SQLSTATE in psycopg; the server's words for
# a refused login are fixed. They are read, never said.
_REFUSALS = (
    (
        ("password authentication failed", "no pg_hba.conf entry"),
        Meaning(
            ErrorType.PERMISSION_DENIED,
            "refused the login",
            "Check the user and password in the connection string, "
            "PGPASSWORD or ~/.pgpass.",
        ),
    ),
    (("timeout expired",), Meaning(ErrorType.TIMED_OUT, "did not answer in time")),
)


def _refusal(said: str) -> Meaning:
    for words, meaning in _REFUSALS:
        if any(word in said for word in words):
            return meaning
    return Meaning(ErrorType.UNAVAILABLE, "could not be reached")


class _Relation:
    """The table, read inside the run's REPEATABLE READ transaction."""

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
        self.invalid_values: dict[str, Any] = {}
        self.active = True

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        """Runs a query; one PostgreSQL rejects fails only its own checks.

        A savepoint keeps the transaction, and with it the run's snapshot,
        when PostgreSQL rejects a query.
        """
        if not self.active:
            raise ExecutionError("PostgreSQL read has been released")
        import psycopg

        try:
            _execute(self.connection, SqlQuery("SAVEPOINT quollara_query"))
            rows = _execute(self.connection, query)
            _execute(self.connection, SqlQuery("RELEASE SAVEPOINT quollara_query"))
        except psycopg.Error as exc:
            state = getattr(exc, "sqlstate", None)
            try:
                _execute(
                    self.connection, SqlQuery("ROLLBACK TO SAVEPOINT quollara_query")
                )
            except psycopg.Error as lost:
                self.active = False
                raise ExecutionError(
                    "PostgreSQL ended the run's transaction", engine_code=state
                ) from lost
            if state is not None and state[:2] in ("22", "42"):
                # A value or a statement PostgreSQL cannot compute fails only
                # the checks this query computes.
                raise _failure(exc, SqlQueryError) from exc
            raise _failure(exc) from exc
        return rows

    def fetch(self, query: SqlQuery) -> pa.Table:
        """Transfers rows with their declared types."""
        unsupported = [
            f.name
            for f in self.schema
            if f.metadata and b"quollara:unsupported" in f.metadata
        ]
        if unsupported:
            raise ExecutionError(
                f"cannot transfer PostgreSQL columns of unsupported types: "
                f"{unsupported}"
            )
        rows = self.query(query)
        extras = []
        if rows:
            extras = [
                pa.field(n, pa.int64()) for n in rows[0] if n not in self.schema.names
            ]
        return pa.Table.from_pylist(rows, schema=pa.schema([*self.schema, *extras]))


_COLUMNS = """
SELECT a.attname AS name,
       CASE WHEN tn.nspname = 'pg_catalog' AND t.typtype = 'b'
            THEN t.typname ELSE 'user-defined ' || t.typname END AS type,
       a.atttypmod AS typmod,
       NOT a.attnotnull AS nullable
FROM pg_catalog.pg_attribute a
JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
JOIN pg_catalog.pg_namespace tn ON tn.oid = t.typnamespace
WHERE n.nspname = \x01schema\x01 AND c.relname = \x01table\x01
  AND c.relkind IN ('r', 'p', 'v', 'm')
  AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attnum
"""


def _connect(dataset: PostgreSQLTable) -> Any:
    import psycopg

    source = dataset.source
    if source._connect is not None:
        connection = source._connect()
    else:
        connection = psycopg.connect(
            source._conninfo,
            connect_timeout=source.timeout,
            application_name="quollara",
        )
    connection.autocommit = True
    # Parameters are bound by the server as $1, so the SQL text is sent as
    # it is.
    connection.cursor_factory = psycopg.RawCursor
    return connection


@contextmanager
def open_table(
    dataset: PostgreSQLTable, where: SqlWhere | None = None
) -> Iterator[SqlRelation]:
    """Holds the table in one read-only REPEATABLE READ transaction.

    The table is locked for reading before the snapshot is taken: a table
    that ``TRUNCATE`` or a rewriting ``ALTER TABLE`` changed after the
    snapshot would otherwise read as empty.

    Args:
        dataset: The table, and how to connect.
        where: Makes the condition that selects the rows to read, or None.

    Yields:
        The read, valid until the context exits.

    Raises:
        SourceError: If connecting, the catalog or the transaction fails.
        DatasetNotFoundError: If the table is not there or not visible.
        ExecutionError: If ending the transaction fails.
    """
    try:
        import psycopg
    except ImportError as exc:
        raise SourceError(f"the PostgreSQL driver failed to load: {exc}") from exc
    connection = relation = None
    try:
        try:
            connection = _connect(dataset)
            timeout_ms = dataset.source.timeout * 1000
            info = _execute(
                connection,
                SqlQuery(
                    "SELECT current_database() AS db, "
                    "current_setting('server_version_num')::int AS version, "
                    "current_setting('server_version') AS engine_version, "
                    "current_setting('server_encoding') AS encoding"
                ),
            )[0]
            if int(info["version"]) < _MIN_VERSION:
                raise SourceError(
                    "PostgreSQL 16 or newer is required",
                    error_type=ErrorType.NOT_SUPPORTED,
                )
            if info["encoding"] != "UTF8":
                raise SourceError(
                    f"the database's encoding is {info['encoding']}, not UTF8",
                    error_type=ErrorType.NOT_SUPPORTED,
                    helps="Check a database whose encoding is UTF8.",
                )
            _execute(
                connection,
                SqlQuery(
                    "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; "
                    "SET LOCAL TimeZone = 'UTC'; "
                    "SET LOCAL client_encoding = 'UTF8'; "
                    f"SET LOCAL statement_timeout = {timeout_ms}; "
                    f"SET LOCAL lock_timeout = {timeout_ms}"
                ),
            )
            table = f"{quote(dataset.schema_name)}.{quote(dataset.table_name)}"
            try:
                # Locking takes no snapshot; the catalog's query, next, does.
                _execute(
                    connection, SqlQuery(f"LOCK TABLE {table} IN ACCESS SHARE MODE")
                )
            except psycopg.Error as exc:
                if getattr(exc, "sqlstate", None) in ("42P01", "3F000"):
                    raise DatasetNotFoundError(
                        f"no table {dataset.schema_name}.{dataset.table_name}"
                    ) from exc
                raise
            columns = _execute(
                connection,
                SqlQuery(
                    _COLUMNS,
                    (
                        _string("schema", dataset.schema_name),
                        _string("table", dataset.table_name),
                    ),
                ),
            )
            if not columns:
                raise DatasetNotFoundError(
                    f"no table or view {dataset.schema_name}.{dataset.table_name}"
                )
            schema = declared_schema(columns)
            unknown = set(dataset.order_by) - set(schema.names)
            if unknown:
                raise SourceError(
                    f"order_by columns not found: {sorted(unknown)}",
                    error_type=ErrorType.NOT_FOUND,
                )
            kinds = {str(c["name"]): str(c["type"]) for c in columns}
            selected = ", ".join(
                f"{quote(f.name)}::text AS {quote(f.name)}"
                if kinds[f.name] in AS_TEXT
                else quote(f.name)
                for f in schema
            )
            condition = None if where is None else where(schema)
            filtered = "" if condition is None else f" WHERE {condition.text}"
            rows = SqlQuery(
                f"(SELECT {selected} FROM {table}{filtered}) AS _quollara_rows",
                () if condition is None else condition.parameters,
            )
            snapshot = SnapshotInfo(
                source=(
                    f"postgres://{info['db']}/{dataset.schema_name}/"
                    f"{dataset.table_name}"
                ),
                source_kind=SourceKind.TABLE,
                taken_at=datetime.now(UTC),
                # PostgreSQL keeps no time for a transaction's snapshot.
                data_as_of=None,
                consistency=Consistency.TRANSACTION,
                engine_version=str(info["engine_version"]),
                details={
                    "ordering": ", ".join(dataset.order_by)
                    or "run-local arbitrary order",
                },
            )
            relation = _Relation(
                connection, rows, tuple(dataset.order_by), schema, snapshot
            )
        except QuollaraError:
            raise
        except Exception as exc:
            raise _failure(exc, SourceError) from exc
        yield relation
    finally:
        failed = sys.exception() is not None
        if relation is not None:
            relation.active = False
        if connection is not None:
            try:
                # The transaction only read; ending it releases its snapshot.
                _execute(connection, SqlQuery("ROLLBACK"))
                connection.close()
            except Exception as exc:
                if not failed:
                    raise ExecutionError(
                        "PostgreSQL could not end the read's transaction"
                    ) from exc


def _string(name: str, value: str) -> Any:
    from quollara.core.sql import SqlParameter

    return SqlParameter(name, value, pa.string())
