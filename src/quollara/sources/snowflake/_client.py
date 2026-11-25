"""The Snowflake connector boundary: one read pinned through Time Travel."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

import pyarrow as pa

from quollara.core import engine_jobs
from quollara.core.arrow import readable
from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
)
from quollara.core.result import Consistency, SourceInfo, SourceKind
from quollara.core.runtime import InvalidValues
from quollara.core.sql import (
    SqlInvalidValues,
    SqlParameter,
    SqlQuery,
    SqlQueryError,
    SqlRelation,
    SqlWhere,
    unused_identifier,
)
from quollara.sources._engine import UNMAPPED, Meaning, engine_error
from quollara.sources.snowflake._schema import Guard, declared_schema
from quollara.sources.snowflake._source import SnowflakeTable

_PARAMETER = re.compile(r"\x01([A-Za-z0-9_]+)\x01")


def quote(name: str) -> str:
    """Quotes an identifier exactly, as the catalog keeps it."""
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
            return "inf" if value > 0 else "-inf"
        return repr(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _execute(connection: Any, query: SqlQuery) -> tuple[list[dict[str, Any]], str]:
    """Runs a query with its parameters escaped by the connector as text.

    Every query Snowflake gave an ID is the run's work, recorded as an engine
    job, whether or not it failed.

    Returns:
        The rows, and the query's ID.
    """
    order: list[str] = []

    def mark(found: re.Match[str]) -> str:
        order.append(found.group(1))
        return "%s"

    # The connector formats with %, so every other % is doubled first.
    text = _PARAMETER.sub(mark, query.text.replace("%", "%%"))
    by_name = {p.name: p for p in query.parameters}
    values = tuple(_text(by_name[name].value) for name in order)
    cursor = connection.cursor()
    try:
        cursor.execute(text, values if order else None)
        if cursor.description is None:
            return [], str(cursor.sfqid)
        names = [column[0] for column in cursor.description]
        rows = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
        return rows, str(cursor.sfqid)
    finally:
        # Snowflake gives no ID to a query it never accepted.
        if cursor.sfqid:
            engine_jobs.sent(str(cursor.sfqid))
        cursor.close()


def _rows(connection: Any, query: SqlQuery) -> list[dict[str, Any]]:
    return _execute(connection, query)[0]


# What Snowflake's error numbers mean. Its message is never said: it can
# quote the data.
_CODES = {
    2003: Meaning(
        ErrorType.NOT_FOUND,
        "could not find the table, or it is not visible to the role",
    ),
    2043: Meaning(ErrorType.NOT_FOUND, "could not find the object"),
    3001: Meaning(
        ErrorType.PERMISSION_DENIED,
        "denied the read",
        "Grant the role SELECT on the table, and USAGE on its schema, "
        "database and warehouse.",
    ),
    606: Meaning(
        ErrorType.UNAVAILABLE,
        "has no running warehouse for the session",
        "Give the connection a warehouse the role can use.",
    ),
    604: Meaning(ErrorType.TIMED_OUT, "stopped the query"),
    630: Meaning(ErrorType.TIMED_OUT, "stopped the query at the time limit"),
    707: Meaning(
        ErrorType.UNAVAILABLE,
        "has no Time Travel data for the table at the run's moment",
    ),
    250001: Meaning(
        ErrorType.PERMISSION_DENIED,
        "refused the login",
        "Check the connection's user and key in connections.toml.",
    ),
    390144: Meaning(ErrorType.PERMISSION_DENIED, "refused the key"),
    250003: Meaning(ErrorType.UNAVAILABLE, "could not be reached"),
}


def _failure(
    exc: BaseException, error: type[QuollaraError] = ExecutionError
) -> QuollaraError:
    """Says what went wrong in Snowflake by its error number, never its message."""
    code = getattr(exc, "errno", None)
    meaning = _CODES.get(code, UNMAPPED) if isinstance(code, int) else UNMAPPED
    return engine_error(
        "Snowflake", None if code is None else str(code), meaning, exc, error=error
    )


class _Relation:
    """The table at the run's moment, read through Time Travel."""

    def __init__(
        self,
        connection: Any,
        source: SqlQuery,
        order: tuple[str, ...],
        schema: pa.Schema,
        snapshot: SourceInfo,
        invalid_values: Mapping[str, SqlInvalidValues],
    ) -> None:
        self.connection = connection
        self.source = source
        self.order = order
        self.schema = schema
        self.snapshot = snapshot
        self.invalid_values = dict(invalid_values)
        self.active = True

    def query(self, query: SqlQuery) -> list[dict[str, Any]]:
        """Runs a query; one Snowflake rejects fails only its own checks."""
        if not self.active:
            raise ExecutionError("Snowflake read has been released")
        from snowflake.connector import errors

        try:
            return _rows(self.connection, query)
        except errors.Error as exc:
            state = str(getattr(exc, "sqlstate", "") or "")
            if isinstance(exc, errors.ProgrammingError) and state[:2] in ("22", "42"):
                raise _failure(exc, SqlQueryError) from exc
            raise _failure(exc) from exc

    def fetch(self, query: SqlQuery) -> pa.Table:
        """Transfers rows with their declared types, leaving out unreadable columns."""
        rows = self.query(query)
        extras = []
        if rows:
            extras = [
                pa.field(n, pa.int64()) for n in rows[0] if n not in self.schema.names
            ]
        return pa.Table.from_pylist(
            rows, schema=pa.schema([*readable(self.schema), *extras])
        )


def _connect(dataset: SnowflakeTable) -> Any:
    import snowflake.connector

    source = dataset.source
    if source._connect is not None:
        return source._connect()
    if source.connection_name is not None:
        return snowflake.connector.connect(connection_name=source.connection_name)
    return snowflake.connector.connect()


def _guarded(
    rows: SqlQuery,
    schema: pa.Schema,
    found: list[tuple[str, Guard]],
) -> tuple[SqlQuery, dict[str, SqlInvalidValues]]:
    """Reads values a column's Arrow type cannot hold as missing, flagged.

    The flag beside each such column says where its value was; checks read
    the flag as the value's failure, and no query returns the value.
    """
    names = list(schema.names)
    flags = {}
    for number, (name, _) in enumerate(found, start=1):
        # Numbered, not named after the column, so a long name stays in the
        # engine's limit.
        flags[name] = unused_identifier(f"_invalid_{number}", names)
        names.append(flags[name])
    guards = dict(found)
    columns = [
        f"CASE WHEN {guards[f.name].condition.format(quote(f.name))} THEN NULL "
        f"ELSE {quote(f.name)} END AS {quote(f.name)}"
        if f.name in guards
        else quote(f.name)
        for f in schema
    ]
    columns += [
        f"COALESCE({guards[name].condition.format(quote(name))}, FALSE) "
        f"AS {quote(flag)}"
        for name, flag in flags.items()
    ]
    source = SqlQuery(
        f"(SELECT {', '.join(columns)} FROM {rows.text}) AS _quollara_guarded",
        rows.parameters,
    )
    invalid = {
        name: SqlInvalidValues(
            f"COALESCE({quote(flag)}, FALSE)", InvalidValues(guards[name].valid)
        )
        for name, flag in flags.items()
    }
    return source, invalid


_TABLE = (
    'SELECT TABLE_TYPE AS "kind", RETENTION_TIME AS "retention", '
    'LAST_ALTERED AS "altered" '
    "FROM {db}.INFORMATION_SCHEMA.TABLES "
    "WHERE TABLE_SCHEMA = \x01schema\x01 AND TABLE_NAME = \x01table\x01"
)
_COLUMNS = (
    'SELECT COLUMN_NAME AS "name", DATA_TYPE AS "type", '
    'NUMERIC_PRECISION AS "precision", NUMERIC_SCALE AS "scale", '
    'DATETIME_PRECISION AS "datetime_precision", IS_NULLABLE AS "nullable" '
    "FROM {db}.INFORMATION_SCHEMA.COLUMNS "
    "WHERE TABLE_SCHEMA = \x01schema\x01 AND TABLE_NAME = \x01table\x01 "
    "ORDER BY ORDINAL_POSITION"
)


@contextmanager
def open_table(
    dataset: SnowflakeTable, where: SqlWhere | None = None
) -> Iterator[SqlRelation]:
    """Pins the table at one moment through Time Travel.

    A first statement counts the table's rows; every query of the run reads
    the table ``AT(STATEMENT => …)`` that statement, so all of them read the
    same rows, whatever is loaded meanwhile.

    Args:
        dataset: The table, and how to connect.
        where: Makes the condition that selects the rows to read, or None.

    Yields:
        The read, valid until the context exits.

    Raises:
        SourceError: If connecting or the catalog fails, or the table has no
            Time Travel.
        DatasetNotFoundError: If the table is not there or not visible.
    """
    try:
        from snowflake.connector import errors
    except ImportError as exc:
        raise SourceError(f"the Snowflake driver failed to load: {exc}") from exc
    connection = relation = None
    try:
        try:
            connection = _connect(dataset)
            _rows(
                connection,
                SqlQuery(
                    "ALTER SESSION SET TIMEZONE = 'UTC', "
                    "QUOTED_IDENTIFIERS_IGNORE_CASE = FALSE, "
                    f"STATEMENT_TIMEOUT_IN_SECONDS = {dataset.source.timeout}"
                ),
            )
            info = _rows(
                connection,
                SqlQuery(
                    'SELECT CURRENT_DATABASE() AS "db", CURRENT_SCHEMA() AS "sch", '
                    'CURRENT_VERSION() AS "version"'
                ),
            )[0]
            database = dataset.database or info["db"]
            schema_name = dataset.schema or info["sch"]
            if not database or not schema_name:
                raise SourceError(
                    "the connection has no database or schema, and the table "
                    "names none",
                    error_type=ErrorType.NOT_FOUND,
                    helps="Give the table's database= and schema=.",
                )
            names = (
                SqlParameter("schema", schema_name, pa.string()),
                SqlParameter("table", dataset.table_name, pa.string()),
            )
            found = _rows(
                connection, SqlQuery(_TABLE.format(db=quote(database)), names)
            )
            shown = f"{database}.{schema_name}.{dataset.table_name}"
            if not found:
                raise DatasetNotFoundError(f"no table {shown}")
            kind, retention = found[0]["kind"], found[0]["retention"]
            if kind != "BASE TABLE" or not retention:
                raise SourceError(
                    f"{shown} is a {str(kind).lower()} without Time Travel, which "
                    "holds a run's read",
                    error_type=ErrorType.NOT_SUPPORTED,
                    helps="Check a table whose DATA_RETENTION_TIME_IN_DAYS is "
                    "at least 1, such as the one this view reads.",
                )
            table = (
                f"{quote(database)}.{quote(schema_name)}.{quote(dataset.table_name)}"
            )
            columns = _rows(
                connection, SqlQuery(_COLUMNS.format(db=quote(database)), names)
            )
            schema, guards = declared_schema(columns)
            unknown = set(dataset.order_by) - set(schema.names)
            if unknown:
                raise SourceError(
                    f"order_by columns not found: {sorted(unknown)}",
                    error_type=ErrorType.NOT_FOUND,
                )
            # The statement whose moment every query of the run reads.
            pinned, statement = _execute(
                connection,
                SqlQuery(
                    f'SELECT COUNT(*) AS "n", CURRENT_TIMESTAMP() AS "at" FROM {table}'
                ),
            )
            at = f"{table} AT(STATEMENT => '{statement}')"
            selected = ", ".join(quote(f.name) for f in schema)
            condition = None if where is None else where(schema)
            filtered = "" if condition is None else f" WHERE {condition.text}"
            rows = SqlQuery(
                f"(SELECT {selected} FROM {at}{filtered}) AS _quollara_rows",
                () if condition is None else condition.parameters,
            )
            invalid: dict[str, SqlInvalidValues] = {}
            checked = [(n, g) for n, g in guards.items() if n in schema.names]
            if checked:
                # One scan for every guarded column; only a column with such a
                # value has its rows flagged.
                counts = _rows(
                    connection,
                    SqlQuery(
                        "SELECT "
                        + ", ".join(
                            f'COUNT_IF({g.condition.format(quote(n))}) AS "c{i}"'
                            for i, (n, g) in enumerate(checked)
                        )
                        + f" FROM {rows.text}",
                        rows.parameters,
                    ),
                )[0]
                offending = [
                    (n, g) for i, (n, g) in enumerate(checked) if counts[f"c{i}"]
                ]
                if offending:
                    rows, invalid = _guarded(rows, schema, offending)
            moment = pinned[0]["at"]
            # The table's last change is the read's only if none came between
            # the metadata and the pinned moment.
            again = _rows(
                connection, SqlQuery(_TABLE.format(db=quote(database)), names)
            )
            altered = found[0]["altered"]
            unchanged = bool(again) and again[0]["altered"] == altered
            snapshot = SourceInfo(
                name=f"snowflake://{database}/{schema_name}/{dataset.table_name}",
                kind=SourceKind.TABLE,
                taken_at=datetime.now(UTC),
                data_as_of=moment.astimezone(UTC),
                modified_at=altered.astimezone(UTC)
                if unchanged and altered is not None
                else None,
                consistency=Consistency.TIME_TRAVEL,
                engine_version=str(info["version"]),
                details={
                    "statement": statement,
                    "ordering": ", ".join(dataset.order_by)
                    or "run-local arbitrary order",
                },
            )
            relation = _Relation(
                connection, rows, tuple(dataset.order_by), schema, snapshot, invalid
            )
        except QuollaraError:
            raise
        except errors.Error as exc:
            if getattr(exc, "errno", None) == 2003:
                raise DatasetNotFoundError(
                    f"no table {dataset.table_name}, or not visible to the role"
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
                connection.close()
            except Exception as exc:
                if not failed:
                    raise ExecutionError(
                        "Snowflake could not close the read's connection"
                    ) from exc
