"""Snowflake tables for tests, from the QUOLLARA_SNOWFLAKE_* settings.

QUOLLARA_SNOWFLAKE_ACCOUNT, _USER, _PRIVATE_KEY_FILE, _ROLE, _WAREHOUSE,
_DATABASE and _SCHEMA name a test user that logs in with a key pair and can
create tables in the schema. The warehouse is billed while it runs.
"""

from __future__ import annotations

import math
import os
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import pyarrow as pa
import pytest

from quollara.core.dataset import Dataset
from quollara.core.sql import unused_identifier
from quollara.sources import Snowflake, SnowflakeTable
from support.runtime import Loader

_SETTINGS = (
    "ACCOUNT",
    "USER",
    "PRIVATE_KEY_FILE",
    "ROLE",
    "WAREHOUSE",
    "DATABASE",
    "SCHEMA",
)


@pytest.fixture(scope="session")
def snowflake_connect() -> Callable[[], Any]:
    """A function that connects as the test user, or a skip."""
    settings = {
        name: os.environ.get(f"QUOLLARA_SNOWFLAKE_{name}") for name in _SETTINGS
    }
    if not all(settings.values()):
        pytest.skip("set the QUOLLARA_SNOWFLAKE_* settings for live Snowflake tests")

    def connect() -> Any:
        import snowflake.connector

        return snowflake.connector.connect(
            account=settings["ACCOUNT"],
            user=settings["USER"],
            private_key_file=os.path.expanduser(settings["PRIVATE_KEY_FILE"] or ""),
            role=settings["ROLE"],
            warehouse=settings["WAREHOUSE"],
            database=settings["DATABASE"],
            schema=settings["SCHEMA"],
            login_timeout=60,
            application="quollara-tests",
        )

    return connect


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _value(value: Any) -> Any:
    # Floats are sent as text, so that NaN and the infinities arrive.
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    return value


@contextmanager
def native_table(
    connect: Callable[[], Any],
    declaration: str,
    rows: Sequence[Sequence[Any]],
    *,
    order_by: Sequence[str] = (),
) -> Iterator[SnowflakeTable]:
    """Creates a table with these rows, and drops it afterwards."""
    table = f"TEST_{uuid.uuid4().hex.upper()}"
    connection = connect()
    try:
        cursor = connection.cursor()
        cursor.execute("ALTER SESSION SET TIMEZONE = 'UTC'")
        cursor.execute(f"CREATE TABLE {quote(table)} ({declaration})")
        try:
            if rows:
                marks = ", ".join(["%s"] * len(rows[0]))
                cursor.executemany(
                    f"INSERT INTO {quote(table)} VALUES ({marks})",
                    [tuple(_value(v) for v in row) for row in rows],
                )
            yield Snowflake(connect=connect).table(table, order_by=order_by)
        finally:
            cursor.execute(f"DROP TABLE IF EXISTS {quote(table)}")
    finally:
        connection.close()


_DECLARED: list[tuple[Any, str, pa.DataType]] = [
    (pa.types.is_boolean, "BOOLEAN", pa.bool_()),
    (pa.types.is_int8, "NUMBER(3,0)", pa.int64()),
    (pa.types.is_int16, "NUMBER(5,0)", pa.int64()),
    (pa.types.is_int32, "NUMBER(10,0)", pa.int64()),
    (pa.types.is_int64, "NUMBER(19,0)", pa.int64()),
    (pa.types.is_uint8, "NUMBER(3,0)", pa.int64()),
    (pa.types.is_uint16, "NUMBER(5,0)", pa.int64()),
    (pa.types.is_uint32, "NUMBER(10,0)", pa.int64()),
    (pa.types.is_floating, "FLOAT", pa.float64()),
    (pa.types.is_string, "TEXT", pa.string()),
    (pa.types.is_large_string, "TEXT", pa.string()),
    (pa.types.is_string_view, "TEXT", pa.string()),
    (pa.types.is_binary, "BINARY", pa.binary()),
    (pa.types.is_large_binary, "BINARY", pa.binary()),
    (pa.types.is_date32, "DATE", pa.date32()),
    (pa.types.is_date64, "DATE", pa.date32()),
]


def _declared(dtype: pa.DataType) -> tuple[str, pa.DataType] | None:
    if pa.types.is_dictionary(dtype):
        return _declared(dtype.value_type)
    for test, declared, stored in _DECLARED:
        if test(dtype):
            return declared, stored
    if (
        pa.types.is_decimal128(dtype)
        and 1 <= dtype.precision <= 38
        and 0 <= dtype.scale <= 37
    ):
        if dtype.scale == 0:
            return f"NUMBER({dtype.precision},0)", pa.int64()
        return f"NUMBER({dtype.precision},{dtype.scale})", dtype
    if pa.types.is_timestamp(dtype):
        if dtype.tz is None:
            return "TIMESTAMP_NTZ(6)", pa.timestamp("us")
        return "TIMESTAMP_TZ(6)", pa.timestamp("us", "UTC")
    if pa.types.is_time(dtype):
        return "TIME(6)", pa.time64("us")
    return None


def snowflake_storage(dtype: pa.DataType) -> pa.DataType | None:
    """Snowflake's storage for an Arrow type, as the source reads it back.

    Every integer is a NUMBER, read as Int64, and every float a double.
    Lists, structs, durations and unsigned 64-bit integers are not read.
    """
    declared = _declared(dtype)
    return None if declared is None else declared[1]


def snowflake_loader(connect: Callable[[], Any]) -> Loader:
    """Loads Arrow tables into Snowflake, ordered by a position column."""

    @contextmanager
    def load(table: pa.Table) -> Iterator[Dataset]:
        position = unused_identifier("POSITION", table.column_names)
        columns = [f"{quote(position)} NUMBER(19,0)"]
        for field in table.schema:
            declared = _declared(field.type)
            assert declared is not None  # NativeRuntime skips what it can't hold
            columns.append(f"{quote(field.name)} {declared[0]}")
        rows = [
            (index, *(row[name] for name in table.column_names))
            for index, row in enumerate(table.to_pylist())
        ]
        with native_table(connect, ", ".join(columns), rows, order_by=[position]) as t:
            yield t

    return load
