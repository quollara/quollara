"""Native Trino fixtures seeded explicitly outside the SDK."""

import os
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import pyarrow as pa
import pytest

from quollara.core.dataset import Dataset
from quollara.core.sql import unused_identifier
from quollara.sources.trino import Trino, TrinoTable
from support.runtime import Loader


@pytest.fixture(scope="module")
def trino_connect() -> Callable[[], Any]:
    """Connect to an explicitly configured disposable test cluster."""
    from trino.dbapi import connect

    host = os.environ.get("QUOLLARA_TRINO_HOST")
    if not host:
        pytest.skip("set QUOLLARA_TRINO_HOST for live Trino tests")

    def factory() -> Any:
        return connect(  # type: ignore[no-untyped-call]
            host=host,
            port=int(os.environ.get("QUOLLARA_TRINO_PORT", "18080")),
            user="quollara_tests",
            timezone="UTC",
            request_timeout=30,
            max_attempts=1,
            legacy_prepared_statements=False,
        )

    with factory() as connection:
        cursor = connection.cursor()
        for name in ("quollara_tests", "quollara_work"):
            cursor.execute(f"CREATE SCHEMA IF NOT EXISTS memory.{name}").fetchall()
        cursor.close()
    return factory


@contextmanager
def native_table(
    connect: Callable[[], Any],
    declaration: str,
    rows: Sequence[Sequence[Any]],
    *,
    order_by: Sequence[str] = (),
    casts: Sequence[str] | None = None,
    values: Sequence[str] | None = None,
) -> Iterator[TrinoTable]:
    """Create and drop a uniquely named native fixture with declared types.

    ``casts`` gives each value's declared type, for values whose parameter
    type Trino does not insert into the column implicitly, such as REAL.
    ``values`` instead gives each value's SQL, with ``?`` for its parameter,
    such as ``json_parse(?)``: a cast to JSON would make text a JSON string.
    """
    name = "test_" + uuid.uuid4().hex
    with connect() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                f"CREATE TABLE memory.quollara_tests.{name} ({declaration})"
            ).fetchall()
            if rows:
                placeholders = ", ".join(
                    "("
                    + ",".join(
                        values[i]
                        if values is not None
                        else "?"
                        if casts is None
                        else f"CAST(? AS {casts[i]})"
                        for i in range(len(row))
                    )
                    + ")"
                    for row in rows
                )
                cursor.execute(
                    f"INSERT INTO memory.quollara_tests.{name} VALUES {placeholders}",
                    [value for row in rows for value in row],
                ).fetchall()
            yield Trino(
                connect=connect,
                working_catalog="memory",
                working_schema="quollara_work",
            ).table(name, catalog="memory", schema="quollara_tests", order_by=order_by)
        finally:
            cursor.execute(
                f"DROP TABLE IF EXISTS memory.quollara_tests.{name}"
            ).fetchall()
            cursor.close()


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _declared(dtype: pa.DataType) -> tuple[str, pa.DataType] | None:
    """Trino's declared type for an Arrow type, and the type it reads back as."""
    if pa.types.is_dictionary(dtype):
        return _declared(dtype.value_type)
    if (
        pa.types.is_string(dtype)
        or pa.types.is_large_string(dtype)
        or pa.types.is_string_view(dtype)
    ):
        return "VARCHAR", pa.string()
    if pa.types.is_decimal128(dtype):
        return f"DECIMAL({dtype.precision}, {dtype.scale})", dtype
    if pa.types.is_date(dtype):
        return "DATE", pa.date32()
    if pa.types.is_time(dtype) and dtype.unit != "ns":
        return "TIME(6)", pa.time64("us")
    if pa.types.is_timestamp(dtype) and dtype.unit != "ns":
        if dtype.tz:
            return "TIMESTAMP(6) WITH TIME ZONE", pa.timestamp("us", tz="UTC")
        return "TIMESTAMP(6)", pa.timestamp("us")
    if (
        pa.types.is_list(dtype)
        or pa.types.is_large_list(dtype)
        or pa.types.is_fixed_size_list(dtype)
    ):
        item = _declared(dtype.value_type)
        if item is None:
            return None
        return f"ARRAY({item[0]})", pa.list_(pa.field("item", item[1]))
    if pa.types.is_struct(dtype):
        children = [(field.name, _declared(field.type)) for field in dtype.fields]
        declared = [(name, child) for name, child in children if child is not None]
        if len(declared) < len(children) or not declared:
            return None
        text = ", ".join(f"{_quote(name)} {child[0]}" for name, child in declared)
        stored = pa.struct([pa.field(name, child[1]) for name, child in declared])
        return f"ROW({text})", stored
    exact = {
        pa.bool_(): "BOOLEAN",
        pa.int8(): "TINYINT",
        pa.int16(): "SMALLINT",
        pa.int32(): "INTEGER",
        pa.int64(): "BIGINT",
        pa.float32(): "REAL",
        pa.float64(): "DOUBLE",
        pa.binary(): "VARBINARY",
    }
    name = exact.get(dtype)
    return None if name is None else (name, dtype)


def trino_storage(dtype: pa.DataType) -> pa.DataType | None:
    """Trino's storage for an Arrow type, as the Trino source reads it back.

    Times and timestamps become microseconds, zoned ones in UTC. Trino has
    no exact intervals or unsigned integers, and no table or view can hold an
    untyped column.
    """
    declared = _declared(dtype)
    return None if declared is None else declared[1]


def _parameter(value: Any, dtype: pa.DataType) -> Any:
    # The client sends tuples as ROW values and lists as ARRAY values.
    if value is None:
        return None
    if pa.types.is_struct(dtype):
        return tuple(_parameter(value[f.name], f.type) for f in dtype.fields)
    if pa.types.is_list(dtype) or pa.types.is_large_list(dtype):
        return [_parameter(item, dtype.value_type) for item in value]
    if pa.types.is_fixed_size_list(dtype):
        return [_parameter(item, dtype.value_type) for item in value]
    return value


def trino_loader(connect: Callable[[], Any]) -> Loader:
    """Loads Arrow tables into Trino's memory catalog, in their row order.

    A position column orders the rows, since Trino scans have no order.
    """

    @contextmanager
    def load(table: pa.Table) -> Iterator[Dataset]:
        folded = [name for name in table.column_names if name != name.lower()]
        if folded:
            pytest.skip(f"trino folds column names to lower case: {folded}")
        position = unused_identifier("position", table.column_names)
        casts = ["BIGINT"]
        columns = [f"{_quote(position)} BIGINT"]
        for field in table.schema:
            declared = _declared(field.type)
            assert declared is not None  # NativeRuntime skips what Trino can't hold
            casts.append(declared[0])
            columns.append(f"{_quote(field.name)} {declared[0]}")
        rows = [
            (index, *(_parameter(row[f.name], f.type) for f in table.schema))
            for index, row in enumerate(table.to_pylist())
        ]
        with native_table(
            connect, ", ".join(columns), rows, order_by=[position], casts=casts
        ) as native:
            yield native

    return load
