"""A real classic Spark session, and loading Arrow tables into it, for tests."""

from collections.abc import Iterator
from contextlib import contextmanager

import pyarrow as pa
import pytest
from pyspark.sql import SparkSession
from pyspark.sql.pandas.types import from_arrow_schema

from quollara.core.dataset import Dataset
from quollara.sources import SparkDataFrame
from support.runtime import Loader


@pytest.fixture(scope="session")
def spark_session() -> Iterator[SparkSession]:
    """Starts local Spark without changing an existing caller application."""
    session = (
        SparkSession.builder.master("local[2]")
        .appName("Quollara native conformance")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.ui.showConsoleProgress", "false")
        .getOrCreate()
    )
    session.sparkContext.setLogLevel("ERROR")
    try:
        yield session
    finally:
        session.stop()


def spark_storage(dtype: pa.DataType) -> pa.DataType | None:
    """Spark 4.0's storage for an Arrow type, as the Spark source reads it back.

    Timestamps become microseconds, in UTC when they have a time zone. Spark
    holds no time-of-day, interval, unsigned or nanosecond values.
    """
    if pa.types.is_dictionary(dtype):
        return spark_storage(dtype.value_type)
    if pa.types.is_string(dtype) or pa.types.is_large_string(dtype):
        return pa.string()
    if pa.types.is_string_view(dtype):
        return pa.string()
    if pa.types.is_timestamp(dtype):
        if dtype.unit == "ns":
            return None
        return pa.timestamp("us", tz="UTC" if dtype.tz else None)
    if pa.types.is_date(dtype):
        return pa.date32()
    if pa.types.is_decimal128(dtype):
        return dtype
    if (
        pa.types.is_list(dtype)
        or pa.types.is_large_list(dtype)
        or pa.types.is_fixed_size_list(dtype)
    ):
        item = spark_storage(dtype.value_type)
        if item is None:
            return None
        return pa.list_(pa.field("element", item, dtype.value_field.nullable))
    if pa.types.is_struct(dtype):
        fields = []
        for field in dtype.fields:
            child = spark_storage(field.type)
            if child is None:
                return None
            fields.append(pa.field(field.name, child, field.nullable))
        return pa.struct(fields)
    exact = (
        pa.null(),
        pa.bool_(),
        pa.int8(),
        pa.int16(),
        pa.int32(),
        pa.int64(),
        pa.float32(),
        pa.float64(),
        pa.binary(),
    )
    return dtype if dtype in exact else None


def spark_loader(session: SparkSession) -> Loader:
    """Loads Arrow tables into Spark DataFrames, with their exact Spark types.

    An explicit schema keeps naive timestamps ``timestamp_ntz`` and untyped
    columns ``void``; inferring one would read them differently.
    """

    @contextmanager
    def load(table: pa.Table) -> Iterator[Dataset]:
        schema = from_arrow_schema(table.schema, prefer_timestamp_ntz=True)
        yield SparkDataFrame(session.createDataFrame(table, schema=schema))

    return load
