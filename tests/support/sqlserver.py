"""Explicit native SQL Server seeding, outside the SDK's execution path."""

import os
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import pytest

from quollara.sources.sqlserver import SQLServer, SQLServerTable


@pytest.fixture(scope="module")
def sqlserver_connection_string() -> str:
    value = os.environ.get("QUOLLARA_SQLSERVER_CONNECTION_STRING")
    if not value:
        pytest.skip(
            "set QUOLLARA_SQLSERVER_CONNECTION_STRING for live SQL Server tests"
        )
    return value


@contextmanager
def native_table(
    connection_string: str,
    declaration: str,
    rows: Sequence[Sequence[Any]],
    *,
    order_by: Sequence[str] = ("id",),
) -> Iterator[SQLServerTable]:
    import mssql_python

    connection = mssql_python.connect(connection_string, timeout=10)
    connection.autocommit = True
    table = "test_" + uuid.uuid4().hex
    cursor = connection.cursor()
    try:
        cursor.execute(f"CREATE TABLE dbo.[{table}] ({declaration})")
        if rows:
            for row in rows:
                placeholders = ",".join(
                    "CONVERT(nvarchar(max), ?)" if isinstance(v, str) else "?"
                    for v in row
                )
                values = tuple(
                    v.encode("utf-16-le") if isinstance(v, str) else v for v in row
                )
                cursor.execute(
                    f"INSERT INTO dbo.[{table}] VALUES ({placeholders})", values
                )
        yield SQLServer(connection_string=connection_string).table(
            table, order_by=order_by
        )
    finally:
        cursor.execute(f"DROP TABLE IF EXISTS dbo.[{table}]")
        cursor.close()
        connection.close()
