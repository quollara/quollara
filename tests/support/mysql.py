"""MySQL tables for tests, from QUOLLARA_MYSQL_URL."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import unquote, urlsplit

import pyarrow as pa
import pytest

from quollara.core.dataset import Dataset
from quollara.core.sql import unused_identifier
from quollara.sources import MySQL, MySQLTable
from support.runtime import Loader


@pytest.fixture(scope="session")
def mysql_url() -> str:
    """The URL of the server for live tests, or a skip."""
    value = os.environ.get("QUOLLARA_MYSQL_URL")
    if not value:
        pytest.skip("set QUOLLARA_MYSQL_URL for live MySQL tests")
    return value


def connect(url: str) -> Any:
    import pymysql  # type: ignore[import-untyped]

    parts = urlsplit(url)
    return pymysql.connect(
        host=parts.hostname,
        port=parts.port or 3306,
        user=unquote(parts.username or ""),
        password=unquote(parts.password or ""),
        database=unquote(parts.path.strip("/")),
        charset="utf8mb4",
        autocommit=True,
    )


def quote(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


@contextmanager
def native_table(
    url: str,
    declaration: str,
    rows: Sequence[Sequence[Any]],
    *,
    order_by: Sequence[str] = (),
) -> Iterator[MySQLTable]:
    """Creates an InnoDB table with these rows, and drops it afterwards."""
    table = f"test_{uuid.uuid4().hex}"
    connection = connect(url)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET SESSION time_zone = '+00:00'")
            cursor.execute(
                f"CREATE TABLE {quote(table)} ({declaration}) ENGINE=InnoDB "
                "DEFAULT CHARSET=utf8mb4"
            )
        try:
            if rows:
                marks = ", ".join(["%s"] * len(rows[0]))
                with connection.cursor() as cursor:
                    cursor.executemany(
                        f"INSERT INTO {quote(table)} VALUES ({marks})", rows
                    )
            yield MySQL(url).table(table, order_by=order_by)
        finally:
            with connection.cursor() as cursor:
                cursor.execute(f"DROP TABLE IF EXISTS {quote(table)}")
    finally:
        connection.close()


_DECLARED: list[tuple[Any, str, pa.DataType]] = [
    (pa.types.is_int8, "SMALLINT", pa.int16()),
    (pa.types.is_int16, "SMALLINT", pa.int16()),
    (pa.types.is_int32, "INT", pa.int32()),
    (pa.types.is_int64, "BIGINT", pa.int64()),
    (pa.types.is_uint8, "SMALLINT", pa.int16()),
    (pa.types.is_uint16, "INT", pa.int32()),
    (pa.types.is_uint32, "BIGINT", pa.int64()),
    (pa.types.is_float32, "FLOAT", pa.float32()),
    (pa.types.is_float64, "DOUBLE", pa.float64()),
    (pa.types.is_string, "LONGTEXT", pa.string()),
    (pa.types.is_large_string, "LONGTEXT", pa.string()),
    (pa.types.is_string_view, "LONGTEXT", pa.string()),
    (pa.types.is_binary, "LONGBLOB", pa.binary()),
    (pa.types.is_large_binary, "LONGBLOB", pa.binary()),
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
        # MySQL's DECIMAL holds a scale of at most 30.
        pa.types.is_decimal128(dtype)
        and 1 <= dtype.precision <= 38
        and 0 <= dtype.scale <= 30
    ):
        return f"DECIMAL({dtype.precision},{dtype.scale})", dtype
    if pa.types.is_timestamp(dtype):
        if dtype.tz is None:
            return "DATETIME(6)", pa.timestamp("us")
        return "TIMESTAMP(6) NULL", pa.timestamp("us", "UTC")
    return None


def mysql_storage(dtype: pa.DataType) -> pa.DataType | None:
    """MySQL's storage for an Arrow type, as the source reads it back.

    MySQL has no boolean, list, struct or time-of-day type that this
    release reads, and its floats hold no NaN or infinity.
    """
    declared = _declared(dtype)
    return None if declared is None else declared[1]


_EARLIEST = date(1000, 1, 1)
_TIMESTAMPS = (
    datetime(1970, 1, 1, 0, 0, 1, tzinfo=UTC),
    datetime(2038, 1, 19, 3, 14, 7, tzinfo=UTC),
)


def _held(value: Any) -> bool:
    if isinstance(value, float):
        return value == value and value not in (float("inf"), float("-inf"))
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return _TIMESTAMPS[0] <= value <= _TIMESTAMPS[1]
        return value.date() >= _EARLIEST
    if isinstance(value, date):
        return value >= _EARLIEST
    return True


def held_by_mysql(table: pa.Table) -> pa.Table:
    """Replaces values MySQL cannot hold by nulls.

    NaN and infinities, dates before the year 1000, and time-zone
    timestamps outside TIMESTAMP's 1970 to 2038.
    """
    for index, field in enumerate(table.schema):
        if not (pa.types.is_floating(field.type) or pa.types.is_temporal(field.type)):
            continue
        values = table.column(index).to_pylist()
        kept = [value if value is None or _held(value) else None for value in values]
        table = table.set_column(index, field, pa.array(kept, field.type))
    return table


def mysql_loader(url: str) -> Loader:
    """Loads Arrow tables into MySQL, ordered by a position column."""

    @contextmanager
    def load(table: pa.Table) -> Iterator[Dataset]:
        if not held_by_mysql(table).equals(table):
            pytest.skip("mysql cannot hold NaN, infinities, or dates before 1000")
        position = unused_identifier("position", table.column_names)
        columns = [f"{quote(position)} BIGINT"]
        for field in table.schema:
            declared = _declared(field.type)
            assert declared is not None  # NativeRuntime skips what it can't hold
            columns.append(f"{quote(field.name)} {declared[0]}")
        rows = [
            (index, *(row[name] for name in table.column_names))
            for index, row in enumerate(table.to_pylist())
        ]
        with native_table(url, ", ".join(columns), rows, order_by=[position]) as native:
            yield native

    return load
