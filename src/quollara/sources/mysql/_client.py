"""The PyMySQL boundary: one read-only consistent-snapshot transaction per read."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import pyarrow as pa

from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
)
from quollara.core.result import Consistency, SnapshotInfo, SourceKind
from quollara.core.sql import (
    SqlParameter,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    SqlWhere,
)
from quollara.sources._engine import UNMAPPED, Meaning, engine_error
from quollara.sources.mysql._schema import declared_schema
from quollara.sources.mysql._source import MySQLTable

_PARAMETER = re.compile(r"\x01([A-Za-z0-9_]+)\x01")

# Identifiers are quoted as in standard SQL, and the session's own settings
# cannot change what a query means.
_SQL_MODE = (
    "ANSI_QUOTES,ONLY_FULL_GROUP_BY,STRICT_ALL_TABLES,NO_ZERO_IN_DATE,"
    "NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION"
)


def quote(name: str) -> str:
    """Quotes an identifier exactly, as ANSI_QUOTES reads it."""
    return '"' + name.replace('"', '""') + '"'


def _text(value: Any) -> str | None:
    """A literal's value as text, which the dialect casts to its type."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, datetime):
        moment: datetime = value
        if moment.utcoffset() is not None:
            moment = moment.astimezone(UTC).replace(tzinfo=None)
        return moment.isoformat(sep=" ", timespec="microseconds")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _execute(connection: Any, query: SqlQuery) -> list[dict[str, Any]]:
    """Runs a query, its parameters escaped by the driver as text."""
    values: list[str | None] = []
    order: list[str] = []

    def mark(found: re.Match[str]) -> str:
        order.append(found.group(1))
        return "%s"

    # The driver formats with %, so every other % is doubled first.
    text = _PARAMETER.sub(mark, query.text.replace("%", "%%"))
    by_name = {p.name: p for p in query.parameters}
    values = [_text(by_name[name].value) for name in order]
    with connection.cursor() as cursor:
        cursor.execute(text, values if order else None)
        if cursor.description is None:
            return []
        names = [column[0] for column in cursor.description]
        # A TIMESTAMP is a moment, which a session in UTC reads in UTC.
        moments = [column[1] == _TIMESTAMP for column in cursor.description]
        return [
            {
                name: value.replace(tzinfo=UTC)
                if moment and isinstance(value, datetime)
                else value
                for name, value, moment in zip(names, row, moments, strict=True)
            }
            for row in cursor.fetchall()
        ]


_TIMESTAMP = 7
"""MySQL's type code of a TIMESTAMP value, as the driver describes it."""


# What MySQL's error numbers mean. Its message is never said: it can quote
# the data.
_CODES = {
    1146: Meaning(ErrorType.NOT_FOUND, "could not find the table"),
    1049: Meaning(ErrorType.NOT_FOUND, "could not find the database"),
    1054: Meaning(ErrorType.NOT_FOUND, "could not find a column"),
    1044: Meaning(ErrorType.PERMISSION_DENIED, "denied access to the database"),
    1045: Meaning(
        ErrorType.PERMISSION_DENIED,
        "refused the login",
        "Check the user and password in the URL or in ~/.my.cnf.",
    ),
    1142: Meaning(
        ErrorType.PERMISSION_DENIED,
        "denied the read",
        "Grant SELECT on the table.",
    ),
    1143: Meaning(ErrorType.PERMISSION_DENIED, "denied a column"),
    3024: Meaning(ErrorType.TIMED_OUT, "stopped the query at the time limit"),
    1205: Meaning(ErrorType.TIMED_OUT, "stopped waiting for a lock"),
    1213: Meaning(ErrorType.UNAVAILABLE, "ended the read to resolve a deadlock"),
    1412: Meaning(
        ErrorType.UNAVAILABLE,
        "changed the table's definition during the read",
        "Run again.",
    ),
    2003: Meaning(ErrorType.UNAVAILABLE, "could not be reached"),
    2005: Meaning(ErrorType.UNAVAILABLE, "could not be found"),
    2006: Meaning(ErrorType.UNAVAILABLE, "lost the connection"),
    2013: Meaning(ErrorType.UNAVAILABLE, "lost the connection"),
    1040: Meaning(ErrorType.LIMIT_EXCEEDED, "has too many connections"),
}

# Errors after which the transaction, and with it the snapshot, is gone.
_ENDS_READ = frozenset({1205, 1213, 1412, 2006, 2013})


def _code(exc: BaseException) -> int | None:
    args = getattr(exc, "args", ())
    return args[0] if args and isinstance(args[0], int) else None


def _failure(
    exc: BaseException, error: type[QuollaraError] = ExecutionError
) -> QuollaraError:
    """Says what went wrong in MySQL by its error number, never its message."""
    code = _code(exc)
    meaning = UNMAPPED if code is None else _CODES.get(code, UNMAPPED)
    return engine_error(
        "MySQL", None if code is None else str(code), meaning, exc, error=error
    )


class _Relation:
    """The table, read inside the run's consistent-snapshot transaction."""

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
        """Runs a query; one MySQL rejects fails only its own checks.

        A statement's error does not end a MySQL transaction, except those
        that roll it back, which end the read.
        """
        if not self.active:
            raise ExecutionError("MySQL read has been released")
        import pymysql  # type: ignore[import-untyped]

        try:
            return _execute(self.connection, query)
        except pymysql.MySQLError as exc:
            code = _code(exc)
            if code in _ENDS_READ:
                self.active = False
                raise _failure(exc) from exc
            if (
                isinstance(
                    exc,
                    (
                        pymysql.err.DataError,
                        pymysql.err.ProgrammingError,
                        pymysql.err.InternalError,
                        pymysql.err.OperationalError,
                    ),
                )
                and code is not None
                and code < 2000
            ):
                raise _failure(exc, SqlQueryError) from exc
            raise _failure(exc) from exc

    def fetch(self, query: SqlQuery) -> pa.Table:
        """Transfers rows with their declared types."""
        unsupported = [
            f.name
            for f in self.schema
            if f.metadata and b"quollara:unsupported" in f.metadata
        ]
        if unsupported:
            raise ExecutionError(
                f"cannot transfer MySQL columns of unsupported types: {unsupported}"
            )
        rows = self.query(query)
        extras = []
        if rows:
            extras = [
                pa.field(n, pa.int64()) for n in rows[0] if n not in self.schema.names
            ]
        return pa.Table.from_pylist(rows, schema=pa.schema([*self.schema, *extras]))


def _connect(dataset: MySQLTable) -> Any:
    import pymysql

    source = dataset.source
    if source._connect is not None:
        connection = source._connect()
    else:
        parts = urlsplit(source._url)
        settings: dict[str, Any] = {
            "connect_timeout": source.timeout,
            "charset": "utf8mb4",
            "autocommit": True,
        }
        option_file = Path(os.path.expanduser("~/.my.cnf"))
        if option_file.is_file():
            settings["read_default_file"] = str(option_file)
        if parts.hostname:
            settings["host"] = parts.hostname
        if parts.port:
            settings["port"] = parts.port
        if parts.username:
            settings["user"] = unquote(parts.username)
        if parts.password is not None:
            settings["password"] = unquote(parts.password)
        connection = pymysql.connect(**settings)
    connection.autocommit(True)
    return connection


_TABLE = (
    "SELECT TABLE_TYPE AS kind, ENGINE AS engine FROM information_schema.TABLES "
    "WHERE TABLE_SCHEMA = \x01database\x01 AND TABLE_NAME = \x01table\x01"
)
_COLUMNS = (
    "SELECT COLUMN_NAME AS name, DATA_TYPE AS type, COLUMN_TYPE AS column_type, "
    "NUMERIC_PRECISION AS `precision`, NUMERIC_SCALE AS scale, "
    "IS_NULLABLE AS nullable FROM information_schema.COLUMNS "
    "WHERE TABLE_SCHEMA = \x01database\x01 AND TABLE_NAME = \x01table\x01 "
    "ORDER BY ORDINAL_POSITION"
)


@contextmanager
def open_table(
    dataset: MySQLTable, where: SqlWhere | None = None
) -> Iterator[SqlRelation]:
    """Holds the table in one read-only consistent-snapshot transaction.

    The table is read once, for no rows, right after the snapshot is taken,
    so that MySQL holds its metadata lock: no other session can change or
    empty the table until the run ends.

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
        import pymysql
    except ImportError as exc:
        raise SourceError(f"the MySQL driver failed to load: {exc}") from exc
    connection = relation = None
    try:
        try:
            connection = _connect(dataset)
            timeout = dataset.source.timeout
            _execute(
                connection,
                SqlQuery(
                    f"SET SESSION sql_mode = '{_SQL_MODE}', time_zone = '+00:00', "
                    "transaction_isolation = 'REPEATABLE-READ', "
                    f"max_execution_time = {timeout * 1000}, "
                    f"lock_wait_timeout = {timeout}, "
                    "character_set_results = 'utf8mb4'"
                ),
            )
            info = _execute(
                connection,
                SqlQuery("SELECT VERSION() AS version, DATABASE() AS db"),
            )[0]
            version = str(info["version"])
            if "mariadb" in version.lower():
                raise SourceError(
                    "MariaDB is not supported: its SQL differs from MySQL's",
                    error_type=ErrorType.NOT_SUPPORTED,
                )
            numbers = tuple(int(n) for n in re.findall(r"\d+", version)[:3])
            if numbers < (8, 0, 17):
                raise SourceError(
                    "MySQL 8.0.17 or newer is required",
                    error_type=ErrorType.NOT_SUPPORTED,
                )
            names = (
                SqlParameter("database", dataset.database, pa.string()),
                SqlParameter("table", dataset.table_name, pa.string()),
            )
            found = _execute(connection, SqlQuery(_TABLE, names))
            if not found:
                raise DatasetNotFoundError(
                    f"no table {dataset.database}.{dataset.table_name}"
                )
            if found[0]["kind"] == "BASE TABLE" and found[0]["engine"] != "InnoDB":
                raise SourceError(
                    f"the table's engine is {found[0]['engine']}, which has no "
                    "consistent reads; only InnoDB tables are supported",
                    error_type=ErrorType.NOT_SUPPORTED,
                )
            table = f"{quote(dataset.database)}.{quote(dataset.table_name)}"
            _execute(
                connection,
                SqlQuery("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"),
            )
            # Reading no rows takes the metadata lock the read keeps.
            _execute(connection, SqlQuery(f"SELECT 1 FROM {table} LIMIT 0"))
            columns = _execute(connection, SqlQuery(_COLUMNS, names))
            schema = declared_schema(columns)
            unknown = set(dataset.order_by) - set(schema.names)
            if unknown:
                raise SourceError(
                    f"order_by columns not found: {sorted(unknown)}",
                    error_type=ErrorType.NOT_FOUND,
                )
            kinds = {str(c["name"]): str(c["type"]).lower() for c in columns}
            # MySQL sends a FLOAT to the client rounded to six digits; widened
            # to DOUBLE in MySQL, which is exact, it arrives as it is stored.
            selected = ", ".join(
                f"CAST({quote(f.name)} AS DOUBLE) AS {quote(f.name)}"
                if kinds[f.name] == "float"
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
                source=f"mysql://{dataset.database}/{dataset.table_name}",
                source_kind=SourceKind.TABLE,
                taken_at=datetime.now(UTC),
                # MySQL keeps no time for a transaction's snapshot.
                data_as_of=None,
                consistency=Consistency.TRANSACTION,
                engine_version=version,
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
        except pymysql.MySQLError as exc:
            if _code(exc) == 1146:
                raise DatasetNotFoundError(
                    f"no table {dataset.database}.{dataset.table_name}"
                ) from exc
            raise _failure(exc, SourceError) from exc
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
                        "MySQL could not end the read's transaction"
                    ) from exc
