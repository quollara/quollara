"""Microsoft driver boundary for snapshot acquisition and result transport."""

from __future__ import annotations

import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from functools import cache
from typing import Any

import pyarrow as pa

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
from quollara.sources.sqlserver._schema import declared_schema
from quollara.sources.sqlserver._source import SQLServerTable


def _quote(name: str) -> str:
    return "[" + name.replace("]", "]]") + "]"


_UNICODE = InvalidValues("valid Unicode")


def _parameter(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)


def _execute(connection: Any, query: SqlQuery) -> list[dict[str, Any]]:
    # Bind values as Unicode, then cast explicitly in the dialect. This avoids
    # driver inference of decimal precision, floating width and local timezones.
    declarations = "".join(
        f"DECLARE @_quollara_{p.name} nvarchar(max) = CONVERT(nvarchar(max), ?);\n"
        for p in query.parameters
    )
    cursor = connection.cursor()
    try:
        cursor.execute(
            declarations + query.text,
            tuple(_parameter(p.value).encode("utf-16-le") for p in query.parameters),
        )
        if cursor.description is None:
            return []
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
    finally:
        cursor.close()


# What SQLSTATEs mean. mssql-python keeps neither SQL Server's error number
# nor the SQLSTATE, so the state is told from the driver's class and its fixed
# description of the state.
_STATES = {
    "42S02": Meaning(ErrorType.NOT_FOUND, "could not find the table"),
    "42S22": Meaning(ErrorType.NOT_FOUND, "could not find a column"),
    "28000": Meaning(
        ErrorType.PERMISSION_DENIED,
        "refused the login",
        "Check the login, its password and the database name.",
    ),
    # SQL Server gives this state to a denied permission and to SQL it cannot
    # run alike.
    "42000": Meaning(
        None, "denied the query, for a missing permission or SQL it cannot run"
    ),
    "08001": Meaning(ErrorType.UNAVAILABLE, "could not be reached"),
    "08004": Meaning(ErrorType.UNAVAILABLE, "refused the connection"),
    "08S01": Meaning(ErrorType.UNAVAILABLE, "lost the connection"),
    "08007": Meaning(ErrorType.UNAVAILABLE, "lost the connection"),
    "HYT00": Meaning(ErrorType.TIMED_OUT, "stopped waiting at the timeout"),
    "HYT01": Meaning(ErrorType.TIMED_OUT, "did not connect within the timeout"),
    "40001": Meaning(
        ErrorType.UNAVAILABLE, "ended the read in a conflict with another session"
    ),
    "HY000": UNMAPPED,
    # Values one check's expression cannot compute: the check's error keeps
    # the state.
    "22003": UNMAPPED,
    "22012": UNMAPPED,
    "22018": UNMAPPED,
}


# The driver says only in its text that it does not trust the server's
# certificate, under the state of a server it could not reach; running again
# would not help.
_UNTRUSTED_CERTIFICATE = Meaning(
    ErrorType.PERMISSION_DENIED,
    "presented a certificate that is not trusted",
    "Check the server's certificate and the server name you connect to. "
    "Set TrustServerCertificate=yes only for a test server.",
)


def _sqlstate(exc: BaseException) -> str | None:
    """The SQLSTATE of a driver error, if it is one of those this module knows."""
    return _known_states().get((type(exc), getattr(exc, "driver_error", None)))


@cache
def _known_states() -> dict[tuple[type, object], str]:
    # The driver's own table gives each state's class and description.
    from mssql_python.exceptions import sqlstate_to_exception

    states: dict[tuple[type, object], str] = {}
    for state in _STATES:
        known = sqlstate_to_exception(state, "")
        if known is not None:
            states[type(known), known.driver_error] = state
    return states


def _failure(
    exc: BaseException, error: type[QuollaraError] = ExecutionError
) -> QuollaraError:
    """Says what went wrong in SQL Server, by its SQLSTATE; never its message."""
    state = _sqlstate(exc)
    meaning = UNMAPPED if state is None else _STATES[state]
    if state == "08001" and "certificate verify failed" in str(
        getattr(exc, "ddbc_error", "")
    ):
        meaning = _UNTRUSTED_CERTIFICATE
    return engine_error("SQL Server", state, meaning, exc, error=error)


class _Relation:
    """The table itself, read inside one SNAPSHOT transaction the run holds."""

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
        if not self.active:
            raise ExecutionError("SQL Server read has been released")
        from mssql_python import (
            DatabaseError,
            DataError,
            IntegrityError,
            ProgrammingError,
        )

        try:
            return _execute(self.connection, query)
        except DatabaseError as exc:
            # Report the category only: driver diagnostics can contain credentials,
            # connection strings or values from the user's data.
            category = type(exc).__name__
            # Some errors end the transaction, and later queries would then
            # read the table outside the run's snapshot.
            state = _sqlstate(exc)
            if self._snapshot_lost():
                self.active = False
                raise ExecutionError(
                    f"sqlserver ended the run's snapshot transaction ({category})",
                    engine_code=state,
                ) from exc
            if isinstance(exc, (DataError, IntegrityError, ProgrammingError)):
                # It fails only the checks this query computes.
                raise _failure(exc, SqlQueryError) from exc
            raise _failure(exc) from exc

    def _snapshot_lost(self) -> bool:
        try:
            state = _execute(self.connection, SqlQuery("SELECT XACT_STATE() AS s"))
        except Exception:
            return True
        return bool(state[0]["s"] != 1)

    def fetch(self, query: SqlQuery) -> pa.Table:
        rows = self.query(query)
        # Source fields use declared types, even when every returned value is
        # null. Internal identity/membership columns are always explicitly typed.
        extras = []
        if rows:
            extras = [
                pa.field(n, pa.int64()) for n in rows[0] if n not in self.schema.names
            ]
        return pa.Table.from_pylist(
            rows, schema=pa.schema([*readable(self.schema), *extras])
        )


def _without_invalid_text(
    rows: SqlQuery, schema: pa.Schema, found: list[tuple[str, str]]
) -> tuple[SqlQuery, dict[str, SqlInvalidValues]]:
    """Reads text that is not valid Unicode as missing, with a flag beside it.

    The driver cannot decode such text, so no query may return it; the flag
    says where it was, and checks read the flag as the value's failure.

    Returns:
        The rows to read instead, and each column's invalid values.
    """
    names = list(schema.names)
    flags = {}
    for number, (name, _) in enumerate(found, start=1):
        # Numbered, not named after the column, so a long name stays in the
        # engine's limit.
        flags[name] = unused_identifier(f"_invalid_{number}", names)
        names.append(flags[name])
    conditions = dict(found)
    columns = [
        f"CASE WHEN {conditions[f.name]} = 1 THEN NULL ELSE {_quote(f.name)} END "
        f"AS {_quote(f.name)}"
        if f.name in conditions
        else _quote(f.name)
        for f in schema
    ]
    columns += [f"{conditions[name]} AS {_quote(flag)}" for name, flag in flags.items()]
    source = SqlQuery(
        f"(SELECT {', '.join(columns)} FROM {rows.text}) AS _quollara_unicode",
        rows.parameters,
    )
    invalid = {
        name: SqlInvalidValues(f"({_quote(flag)} = 1)", _UNICODE)
        for name, flag in flags.items()
    }
    return source, invalid


@contextmanager
def open_table(
    dataset: SQLServerTable, where: SqlWhere | None = None
) -> Iterator[SqlRelation]:
    """Hold the table in place, inside one SNAPSHOT transaction for the run.

    Args:
        dataset: Native table and connection configuration.
        where: Makes the condition that selects the rows to read, or None.

    Yields:
        A stable relation, valid until this context exits: only the rows the
        condition selects, if there is one.

    Raises:
        SourceError: If access, metadata, isolation or acquisition fails, or
            the condition cannot be made.
        ExecutionError: If releasing the dedicated connection fails.
    """
    try:
        from mssql_python import connect
    except ImportError as exc:
        raise SourceError(f"the SQL Server driver failed to load: {exc}") from exc
    connection = relation = None
    try:
        try:
            source = dataset.source
            connection = (
                source._connect()
                if source._connect is not None
                else connect(source._connection_string or "", timeout=source.timeout)
            )
            connection.timeout = source.timeout
            connection.autocommit = True
            # Statement errors must not abort the held transaction; the
            # relation checks it after any error.
            _execute(
                connection,
                SqlQuery(
                    "SET NOCOUNT ON; SET XACT_ABORT OFF; SET ANSI_WARNINGS ON; "
                    "SET ARITHABORT ON;"
                ),
            )
            info = _execute(
                connection,
                SqlQuery(
                    "SELECT DB_NAME() AS db, "
                    "CAST(SERVERPROPERTY('ProductMajorVersion') AS int) AS version, "
                    "CONVERT(varchar(128), SERVERPROPERTY('ProductVersion')) "
                    "AS engine_version, "
                    "snapshot_isolation_state AS isolation, "
                    "compatibility_level AS compatibility "
                    "FROM sys.databases WHERE database_id=DB_ID()"
                ),
            )[0]
            if int(info["version"]) not in (15, 16):
                raise SourceError(
                    "SQL Server 2019 or 2022 is required by this integration",
                    error_type=ErrorType.NOT_SUPPORTED,
                )
            if info["isolation"] != 1:
                raise SourceError(
                    "the database does not allow SNAPSHOT isolation",
                    error_type=ErrorType.NOT_SUPPORTED,
                    helps="Enable ALLOW_SNAPSHOT_ISOLATION on the database.",
                )
            table = f"{_quote(dataset.schema_name)}.{_quote(dataset.table_name)}"
            # The quoted object name is still a bound value in catalog queries.
            params = (SqlParameter("object", table, pa.string()),)
            metadata = SqlQuery(
                "SELECT c.name, t.name AS type, c.precision, c.scale, "
                "c.is_nullable AS nullable "
                "FROM sys.columns c JOIN sys.types t ON c.user_type_id=t.user_type_id "
                "JOIN sys.tables o ON c.object_id=o.object_id "
                "WHERE c.object_id=OBJECT_ID(@_quollara_object, 'U') AND "
                "o.is_memory_optimized=0 "
                "ORDER BY c.column_id",
                params,
            )
            _execute(
                connection,
                SqlQuery(
                    "SET TRANSACTION ISOLATION LEVEL SNAPSHOT; BEGIN TRANSACTION;"
                ),
            )
            before = _execute(connection, metadata)
            if not before:
                raise DatasetNotFoundError(
                    "table not found, not visible, or not a supported native disk table"
                )
            schema = declared_schema(before)
            unknown = set(dataset.order_by) - set(schema.names)
            if unknown:
                raise SourceError(
                    f"order_by columns not found: {sorted(unknown)}",
                    error_type=ErrorType.NOT_FOUND,
                )
            rows = SqlQuery(table)
            if where is not None:
                condition = where(schema)
                rows = SqlQuery(
                    f"(SELECT * FROM {table} WHERE {condition.text}) AS _quollara_rows",
                    condition.parameters,
                )
            # A SNAPSHOT transaction's snapshot starts at its first read of
            # data. Reading no rows starts it before metadata is checked again.
            _execute(connection, SqlQuery(f"SELECT TOP (0) * FROM {table}"))
            if _execute(connection, metadata) != before:
                raise SourceError(
                    "table metadata changed during acquisition",
                    error_type=ErrorType.UNAVAILABLE,
                )
            checks: list[str] = []
            conditions: list[str] = []
            texts: list[str] = []
            for field in schema:
                if not pa.types.is_string(field.type) or field.metadata:
                    continue
                value = f"CONVERT(nvarchar(max), {_quote(field.name)})"
                restored = (
                    f"CONVERT(nvarchar(max), CONVERT(varchar(max), "
                    f"{value} COLLATE Latin1_General_100_BIN2_UTF8))"
                )
                # Text that does not survive UTF-8 and back is not Unicode.
                differs = (
                    f"CONVERT(varbinary(max), {value}) "
                    f"<> CONVERT(varbinary(max), {restored})"
                )
                checks.append(
                    f"COUNT_BIG(CASE WHEN {differs} THEN 1 END) "
                    f"AS {_quote(f'c{len(texts)}')}"
                )
                conditions.append(f"CASE WHEN {differs} THEN 1 ELSE 0 END")
                texts.append(field.name)
            invalid: dict[str, SqlInvalidValues] = {}
            if checks:
                # One scan of the rows read, for every text column; only a
                # column with such a value has its rows checked for it.
                counts = _execute(
                    connection,
                    SqlQuery(
                        f"SELECT {', '.join(checks)} FROM {rows.text}", rows.parameters
                    ),
                )[0]
                found = [
                    (name, conditions[number])
                    for number, name in enumerate(texts)
                    if counts[f"c{number}"]
                ]
                if found:
                    rows, invalid = _without_invalid_text(rows, schema, found)
            snapshot = SourceInfo(
                name=f"sqlserver://{info['db']}/{dataset.schema_name}/{dataset.table_name}",
                kind=SourceKind.TABLE,
                taken_at=datetime.now(UTC),
                # The adapter has no timestamp of the database snapshot boundary.
                data_as_of=None,
                consistency=Consistency.TRANSACTION,
                engine_version=info["engine_version"],
                details={
                    "ordering": ", ".join(dataset.order_by)
                    or "run-local arbitrary order",
                    "compatibility_level": str(info["compatibility"]),
                },
            )
            relation = _Relation(
                connection, rows, tuple(dataset.order_by), schema, snapshot, invalid
            )
        except SourceError:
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
                _execute(connection, SqlQuery("IF @@TRANCOUNT > 0 ROLLBACK"))
                connection.close()
            except Exception as exc:
                if not failed:
                    raise ExecutionError(
                        "SQL Server could not end the read's transaction"
                    ) from exc
