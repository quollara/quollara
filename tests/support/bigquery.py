"""Native BigQuery fixtures, seeded explicitly outside the SDK."""

from __future__ import annotations

import io
import os
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest
from google.cloud import bigquery

import quollara as qa
from quollara.core.dataset import Dataset
from quollara.core.sql import unused_identifier
from quollara.sources.bigquery import BigQueryTable
from support.runtime import Loader


@pytest.fixture(scope="module")
def nested_table(native_table: BigQueryTable) -> Iterator[BigQueryTable]:
    """Seed recursive structures through SQL, without any SDK upload path."""
    client = native_table.source.client
    table_id = native_table.table_id + "_nested"
    config = bigquery.QueryJobConfig(maximum_bytes_billed=50 * 1024**2)
    deep_type = "INT64"
    deep_value = "7"
    # BigQuery's 15 field levels include the root column and scalar leaf.
    for _ in range(14):
        deep_type = f"STRUCT<child {deep_type}>"
        deep_value = f"STRUCT({deep_value} AS child)"
    payload = (
        "STRUCT<customer STRUCT<email STRING, amount NUMERIC, created_at TIMESTAMP>, "
        "`groups` ARRAY<STRUCT<entries ARRAY<STRUCT<quantity INT64>>>>>"
    )
    declared = payload.replace("amount NUMERIC", "amount NUMERIC(10,2)")
    try:
        client.query(
            f"CREATE TABLE `{table_id}` "
            f"(id INT64, payload {declared}, deep {deep_type}) "
            "OPTIONS(expiration_timestamp="
            "TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 1 DAY))",
            job_config=config,
        ).result(timeout=60)
        client.query(
            f"""INSERT INTO `{table_id}` VALUES
            (1, NULL, NULL),
            (2, {payload}(NULL, []), {deep_value}),
            (3, {payload}(STRUCT(NULL, NUMERIC '1.10',
                 TIMESTAMP '2024-02-29 12:00:00+00'),
                 [STRUCT(ARRAY<STRUCT<quantity INT64>>[])]), {deep_value}),
            (4, {payload}(STRUCT('a', NUMERIC '2.20',
                 TIMESTAMP '2024-02-29 12:00:00+00'),
                 [STRUCT([STRUCT(2), STRUCT(3)])]), {deep_value}),
            (5, {payload}(STRUCT('b', NULL, NULL),
                 [STRUCT([STRUCT(-1)])]), {deep_value})""",
            job_config=config,
        ).result(timeout=60)
        yield qa.sources.BigQuery(
            client=client,
            project=native_table.source.project,
            location=native_table.source.location,
            maximum_bytes_billed=50 * 1024**2,
        ).table(table_id, order_by=["id"])
    finally:
        client.delete_table(table_id, not_found_ok=True)


@pytest.fixture(scope="module")
def native_table() -> Iterator[BigQueryTable]:
    project = os.environ.get("QUOLLARA_BIGQUERY_PROJECT")
    if project is None:
        pytest.skip("set QUOLLARA_BIGQUERY_PROJECT for live BigQuery tests")
    location = os.environ.get("QUOLLARA_BIGQUERY_LOCATION", "US")
    dataset_id = os.environ.get("QUOLLARA_BIGQUERY_DATASET", "quollara_spike")
    client = bigquery.Client(project=project, location=location)
    dataset = bigquery.Dataset(f"{project}.{dataset_id}")
    dataset.location = location
    client.create_dataset(dataset, exists_ok=True)
    table_id = f"{project}.{dataset_id}.uat_{uuid.uuid4().hex}"
    config = bigquery.QueryJobConfig(maximum_bytes_billed=50 * 1024**2)
    try:
        client.query(
            f"""CREATE TABLE `{table_id}` (
            id INT64, sku STRING, status STRING, active BOOL,
            n INT64, other INT64, f FLOAT64, g FLOAT64, amount NUMERIC(10,2),
            dates STRING, created DATE, ts TIMESTAMP, local DATETIME, clock TIME,
            nested STRUCT<label STRING>, tags ARRAY<STRING>, data BYTES
        ) OPTIONS(expiration_timestamp=
            TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 1 DAY))""",
            job_config=config,
        ).result(timeout=60)
        client.query(
            f"""INSERT INTO `{table_id}` VALUES
            (1, 'A', 'paid', FALSE, 9223372036854775807, 1,
             CAST('NaN' AS FLOAT64), 1e308, 1.10, '2024-02-29', DATE '2024-02-29',
             TIMESTAMP '2024-02-29 12:00:00+00', DATETIME '2024-02-29 12:00:00',
             TIME '12:00:00', STRUCT('one'), ['a'], b'x'),
            (2, 'A', 'new', FALSE, 0, 1, CAST('NaN' AS FLOAT64), 1e308, 1.10,
             '2023-02-29', NULL, NULL, NULL, NULL, STRUCT('two'), [], b'y'),
            (3, 'B', 'paid', TRUE, -1, 1, CAST('-inf' AS FLOAT64), -1e308, NULL,
             '2024-2-29', NULL, NULL, NULL, NULL, NULL, [], NULL),
            (4, 'B', 'paid', NULL, 1, 1, NULL, 0.0, 2.20,
             NULL, NULL, NULL, NULL, NULL, NULL, [], NULL)
        """,
            job_config=config,
        ).result(timeout=60)
        yield qa.sources.BigQuery(
            project=project,
            location=location,
            client=client,
            maximum_bytes_billed=50 * 1024**2,
        ).table(table_id, name="native_fixture", order_by=["id"])
    finally:
        client.delete_table(table_id, not_found_ok=True)
        cast(Any, client).close()


def _declared(dtype: pa.DataType, level: int = 1) -> tuple[str, pa.DataType] | None:
    """BigQuery's declared type for an Arrow type, and the type it reads back as.

    ``level`` counts the field names on the path to this type: BigQuery
    allows 15, and only letters, digits and underscores in nested names.
    """
    if level > 15:
        return None
    if pa.types.is_dictionary(dtype):
        return _declared(dtype.value_type, level)
    if (
        pa.types.is_string(dtype)
        or pa.types.is_large_string(dtype)
        or pa.types.is_string_view(dtype)
    ):
        return "STRING", pa.string()
    if pa.types.is_signed_integer(dtype):
        return "INT64", pa.int64()
    if pa.types.is_float32(dtype) or pa.types.is_float64(dtype):
        return "FLOAT64", pa.float64()
    if pa.types.is_decimal128(dtype):
        integer = dtype.precision - dtype.scale
        if dtype.scale <= 9 and integer <= 29:
            return f"NUMERIC({dtype.precision}, {dtype.scale})", dtype
        return f"BIGNUMERIC({dtype.precision}, {dtype.scale})", dtype
    if pa.types.is_date(dtype):
        return "DATE", pa.date32()
    if pa.types.is_time(dtype) and dtype.unit != "ns":
        return "TIME", pa.time64("us")
    if pa.types.is_timestamp(dtype) and dtype.unit != "ns":
        if dtype.tz:
            return "TIMESTAMP", pa.timestamp("us", tz="UTC")
        return "DATETIME", pa.timestamp("us")
    if (
        pa.types.is_list(dtype)
        or pa.types.is_large_list(dtype)
        or pa.types.is_fixed_size_list(dtype)
    ):
        item = _declared(dtype.value_type, level)
        if item is None or item[0].startswith("ARRAY"):
            return None  # BigQuery has no arrays of arrays
        return f"ARRAY<{item[0]}>", pa.list_(pa.field("item", item[1]))
    if pa.types.is_struct(dtype):
        children = [
            (field.name, _declared(field.type, level + 1)) for field in dtype.fields
        ]
        declared = [(name, child) for name, child in children if child is not None]
        if len(declared) < len(children) or not declared:
            return None
        if not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n) for n, _ in declared):
            return None
        text = ", ".join(f"`{name}` {child[0]}" for name, child in declared)
        stored = pa.struct([pa.field(name, child[1]) for name, child in declared])
        return f"STRUCT<{text}>", stored
    exact = {pa.bool_(): "BOOL", pa.binary(): "BYTES"}
    name = exact.get(dtype)
    return None if name is None else (name, dtype)


def bigquery_storage(dtype: pa.DataType) -> pa.DataType | None:
    """BigQuery's storage for an Arrow type, as the BigQuery source reads it back.

    Integers become Int64 and floats Float64, which hold their values
    exactly. BigQuery has no untyped, unsigned, interval or nested-array
    columns.
    """
    declared = _declared(dtype)
    return None if declared is None else declared[1]


def _has_missing_list(column: pa.ChunkedArray[Any] | pa.Array[Any]) -> bool:
    if pa.types.is_struct(column.type):
        return any(
            _has_missing_list(pc.struct_field(column, [i]))
            for i in range(column.type.num_fields)
        )
    if not pa.types.is_list(column.type):
        return False
    elements = pc.list_flatten(column)
    return (
        column.null_count > 0
        or elements.null_count > 0
        or (_has_missing_list(elements))
    )


def bigquery_loader(client: bigquery.Client, dataset: str) -> Loader:
    """Loads Arrow tables into BigQuery with free load jobs, in their row order.

    Tables are declared with DDL, which processes no bytes, and expire after
    a day if a run is interrupted. A position column orders the rows.
    """

    @contextmanager
    def load(table: pa.Table) -> Iterator[Dataset]:
        if any(_has_missing_list(column) for column in table.columns):
            pytest.skip("bigquery arrays hold no missing lists or elements")
        names = [n for n in table.column_names if not re.fullmatch(r"[\w ]+", n)]
        if names:
            pytest.skip(f"bigquery column names hold no punctuation: {names}")
        position = unused_identifier("position", table.column_names)
        columns = [f"`{position}` INT64"]
        for field in table.schema:
            declared = _declared(field.type)
            assert declared is not None  # NativeRuntime skips what it can't hold
            columns.append(f"`{field.name}` {declared[0]}")
        table_id = f"{dataset}.conformance_{uuid.uuid4().hex}"
        config = bigquery.QueryJobConfig(maximum_bytes_billed=50 * 1024**2)
        client.query(
            f"CREATE TABLE `{table_id}` ({', '.join(columns)}) OPTIONS("
            "expiration_timestamp=TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 1 DAY))",
            job_config=config,
        ).result(timeout=60)
        try:
            if table.num_rows:
                rows = table.add_column(
                    0, position, pa.array(range(table.num_rows), pa.int64())
                )
                buffer = io.BytesIO()
                pq.write_table(rows, buffer)
                buffer.seek(0)
                options = bigquery.ParquetOptions()  # type: ignore[no-untyped-call]
                options.enable_list_inference = True
                # The declared schema makes naive timestamps DATETIME and keeps
                # BIGNUMERIC, which Parquet alone would load as TIMESTAMP and
                # NUMERIC.
                declared = client.get_table(table_id).schema
                client.load_table_from_file(
                    buffer,
                    table_id,
                    job_config=bigquery.LoadJobConfig(
                        source_format=bigquery.SourceFormat.PARQUET,
                        write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                        parquet_options=options,
                        schema=declared,
                    ),
                ).result(timeout=120)
            yield qa.sources.BigQuery(
                project=client.project,
                location=client.location,
                client=client,
                maximum_bytes_billed=50 * 1024**2,
            ).table(table_id, order_by=[position])
        finally:
            client.delete_table(table_id, not_found_ok=True)

    return load


@pytest.fixture(scope="module")
def bigquery_dataset() -> Iterator[tuple[bigquery.Client, str]]:
    """A client and dataset for loading conformance tables, when asked for.

    The shared suite sends several billed jobs per test, so it runs only when
    ``QUOLLARA_BIGQUERY_CONFORMANCE`` is set, beside the project setting the
    other live BigQuery tests use.
    """
    project = os.environ.get("QUOLLARA_BIGQUERY_PROJECT")
    if project is None or not os.environ.get("QUOLLARA_BIGQUERY_CONFORMANCE"):
        pytest.skip(
            "set QUOLLARA_BIGQUERY_PROJECT and QUOLLARA_BIGQUERY_CONFORMANCE=1 "
            "to run the shared suite on BigQuery; its jobs are billed"
        )
    location = os.environ.get("QUOLLARA_BIGQUERY_LOCATION", "US")
    dataset_id = os.environ.get("QUOLLARA_BIGQUERY_DATASET", "quollara_spike")
    client = bigquery.Client(project=project, location=location)
    dataset = bigquery.Dataset(f"{project}.{dataset_id}")
    dataset.location = location
    client.create_dataset(dataset, exists_ok=True)
    try:
        yield client, f"{project}.{dataset_id}"
    finally:
        cast(Any, client).close()
