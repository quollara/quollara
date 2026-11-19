"""PostgreSQL tables for tests, from QUOLLARA_POSTGRES_CONNINFO."""

from __future__ import annotations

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
from quollara.sources import PostgreSQL, PostgreSQLTable
from support.runtime import Loader


@pytest.fixture(scope="session")
def postgres_conninfo() -> str:
    """The connection string of the server for live tests, or a skip."""
    value = os.environ.get("QUOLLARA_POSTGRES_CONNINFO")
    if not value:
        pytest.skip("set QUOLLARA_POSTGRES_CONNINFO for live PostgreSQL tests")
    return value


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


@contextmanager
def native_table(
    conninfo: str,
    declaration: str,
    rows: Sequence[Sequence[Any]],
    *,
    order_by: Sequence[str] = (),
) -> Iterator[PostgreSQLTable]:
    """Creates a table with these rows, and drops it afterwards."""
    import psycopg

    table = f"test_{uuid.uuid4().hex}"
    with psycopg.connect(conninfo, autocommit=True) as connection:
        connection.execute(f"CREATE TABLE public.{table} ({declaration})")
        try:
            if rows:
                marks = ", ".join(["%s"] * len(rows[0]))
                with connection.cursor() as cursor:
                    cursor.executemany(
                        f"INSERT INTO public.{table} VALUES ({marks})", rows
                    )
            yield PostgreSQL(conninfo).table(table, order_by=order_by)
        finally:
            connection.execute(f"DROP TABLE IF EXISTS public.{table}")


_DECLARED: list[tuple[Any, str, pa.DataType]] = [
    (pa.types.is_boolean, "boolean", pa.bool_()),
    (pa.types.is_int8, "smallint", pa.int16()),
    (pa.types.is_int16, "smallint", pa.int16()),
    (pa.types.is_int32, "integer", pa.int32()),
    (pa.types.is_int64, "bigint", pa.int64()),
    (pa.types.is_uint8, "smallint", pa.int16()),
    (pa.types.is_uint16, "integer", pa.int32()),
    (pa.types.is_uint32, "bigint", pa.int64()),
    (pa.types.is_float16, "real", pa.float32()),
    (pa.types.is_float32, "real", pa.float32()),
    (pa.types.is_float64, "double precision", pa.float64()),
    (pa.types.is_string, "text", pa.string()),
    (pa.types.is_large_string, "text", pa.string()),
    (pa.types.is_string_view, "text", pa.string()),
    (pa.types.is_binary, "bytea", pa.binary()),
    (pa.types.is_large_binary, "bytea", pa.binary()),
    (pa.types.is_date32, "date", pa.date32()),
    (pa.types.is_date64, "date", pa.date32()),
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
        and dtype.scale >= 0
    ):
        return f"numeric({dtype.precision},{dtype.scale})", dtype
    if pa.types.is_timestamp(dtype):
        if dtype.tz is None:
            return "timestamp(6)", pa.timestamp("us")
        return "timestamp(6) with time zone", pa.timestamp("us", "UTC")
    if pa.types.is_time(dtype):
        return "time(6)", pa.time64("us")
    return None


def postgres_storage(dtype: pa.DataType) -> pa.DataType | None:
    """PostgreSQL's storage for an Arrow type, as the source reads it back.

    Lists, structs, intervals, unsigned 64-bit integers and nulls are not
    read by this release.
    """
    declared = _declared(dtype)
    return None if declared is None else declared[1]


def without_nul(table: pa.Table) -> pa.Table:
    """Replaces text holding NUL, which PostgreSQL's text cannot, by nulls."""
    for index, field in enumerate(table.schema):
        if pa.types.is_string(field.type) or pa.types.is_large_string(field.type):
            column = table.column(index)
            nul = [
                value is not None and "\x00" in value for value in column.to_pylist()
            ]
            kept = pc.if_else(pa.array(nul), pa.nulls(len(column), field.type), column)
            table = table.set_column(index, field, kept)
    return table


def postgres_loader(conninfo: str) -> Loader:
    """Loads Arrow tables into PostgreSQL, ordered by a position column."""

    @contextmanager
    def load(table: pa.Table) -> Iterator[Dataset]:
        position = unused_identifier("position", table.column_names)
        columns = [f"{quote(position)} bigint"]
        for field in table.schema:
            declared = _declared(field.type)
            assert declared is not None  # NativeRuntime skips what it can't hold
            columns.append(f"{quote(field.name)} {declared[0]}")
        rows = [
            (index, *(row[name] for name in table.column_names))
            for index, row in enumerate(table.to_pylist())
        ]
        with native_table(
            conninfo, ", ".join(columns), rows, order_by=[position]
        ) as native:
            yield native

    return load
