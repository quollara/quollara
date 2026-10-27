"""Explicit native SQL Server seeding, outside the SDK's execution path."""

import os
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pytest

from quollara.core.dataset import Dataset
from quollara.core.sql import unused_identifier
from quollara.sources.sqlserver import SQLServer, SQLServerTable
from support.runtime import Loader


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


def _declared(dtype: pa.DataType) -> tuple[str, pa.DataType] | None:
    """SQL Server's declared type for an Arrow type, and the type it reads back as."""
    if pa.types.is_dictionary(dtype):
        return _declared(dtype.value_type)
    if (
        pa.types.is_string(dtype)
        or pa.types.is_large_string(dtype)
        or pa.types.is_string_view(dtype)
    ):
        return "nvarchar(max)", pa.string()
    if pa.types.is_decimal128(dtype):
        return f"decimal({dtype.precision},{dtype.scale})", dtype
    if pa.types.is_date(dtype):
        return "date", pa.date32()
    if pa.types.is_time(dtype) and dtype.unit != "ns":
        return "time(6)", pa.time64("us")
    if pa.types.is_timestamp(dtype) and dtype.unit != "ns" and dtype.tz is None:
        return "datetime2(6)", pa.timestamp("us")
    exact = {
        pa.bool_(): "bit",
        # tinyint is unsigned, so signed bytes are stored as smallint.
        pa.int8(): "smallint",
        pa.int16(): "smallint",
        pa.int32(): "int",
        pa.int64(): "bigint",
        pa.float32(): "real",
        pa.float64(): "float",
        pa.binary(): "varbinary(max)",
    }
    name = exact.get(dtype)
    if name is None:
        return None
    return name, pa.int16() if dtype == pa.int8() else dtype


def sqlserver_storage(dtype: pa.DataType) -> pa.DataType | None:
    """SQL Server's storage for an Arrow type, as the source reads it back.

    SQL Server columns are always typed, and this release reads no
    time-zone-aware, nested, interval or unsigned values.
    """
    declared = _declared(dtype)
    return None if declared is None else declared[1]


def finite_floats(table: pa.Table) -> pa.Table:
    """Replaces NaN and infinities, which SQL Server floats cannot hold, by nulls."""
    for index, field in enumerate(table.schema):
        if pa.types.is_floating(field.type):
            column = table.column(index)
            finite = pc.if_else(pc.is_finite(column), column, None)
            table = table.set_column(index, field, finite)
    return table


def sqlserver_loader(connection_string: str) -> Loader:
    """Loads Arrow tables into SQL Server, in their row order.

    A position column orders the rows, since a scan of a heap has no order.
    """

    @contextmanager
    def load(table: pa.Table) -> Iterator[Dataset]:
        floats = [c for c in table.columns if pa.types.is_floating(c.type)]
        if any(pc.any(pc.invert(pc.is_finite(c))).as_py() for c in floats):
            pytest.skip("sqlserver floats cannot hold NaN or infinity")
        position = unused_identifier("position", table.column_names)
        columns = [f"[{position}] bigint"]
        for field in table.schema:
            declared = _declared(field.type)
            assert declared is not None  # NativeRuntime skips what it can't hold
            columns.append(f"[{field.name.replace(']', ']]')}] {declared[0]}")
        rows = [
            (index, *(row[name] for name in table.column_names))
            for index, row in enumerate(table.to_pylist())
        ]
        with native_table(
            connection_string, ", ".join(columns), rows, order_by=[position]
        ) as native:
            yield native

    return load
