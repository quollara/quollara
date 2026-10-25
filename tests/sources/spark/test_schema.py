from typing import Any

import pyarrow as pa
import pytest
from pyspark.sql import types as st

from quollara.sources.spark._schema import declared_schema


class TestDeclaredSchema:
    @pytest.mark.parametrize(
        ("native", "expected"),
        [
            (st.NullType(), pa.null()),
            (st.BooleanType(), pa.bool_()),
            (st.ByteType(), pa.int8()),
            (st.ShortType(), pa.int16()),
            (st.IntegerType(), pa.int32()),
            (st.LongType(), pa.int64()),
            (st.FloatType(), pa.float32()),
            (st.DoubleType(), pa.float64()),
            (st.StringType(), pa.string()),
            (st.BinaryType(), pa.binary()),
            (st.DateType(), pa.date32()),
            (st.TimestampType(), pa.timestamp("us", tz="UTC")),
            (st.TimestampNTZType(), pa.timestamp("us")),
            (st.DecimalType(38, 12), pa.decimal128(38, 12)),
            (
                st.ArrayType(st.LongType(), False),
                pa.list_(pa.field("element", pa.int64(), False)),
            ),
            (
                st.MapType(st.StringType(), st.LongType()),
                pa.map_(pa.string(), pa.int64()),
            ),
            (
                st.StructType([st.StructField("child", st.LongType(), False)]),
                pa.struct([pa.field("child", pa.int64(), False)]),
            ),
        ],
    )
    def test_exact_declared_types_and_nullability(
        self, native: st.DataType, expected: pa.DataType
    ) -> None:
        native_schema = st.StructType(
            [st.StructField("value", native, isinstance(native, st.NullType))]
        )
        assert declared_schema(native_schema.jsonValue()) == pa.schema(
            [pa.field("value", expected, pa.types.is_null(expected))]
        )

    def test_metadata_and_unsupported_nested_types_are_explicit(self) -> None:
        native = st.StructType(
            [
                st.StructField("id", st.LongType(), metadata={"description": "key"}),
                st.StructField(
                    "nested",
                    st.StructType(
                        [
                            st.StructField("ok", st.LongType()),
                            st.StructField("unsupported", st.YearMonthIntervalType()),
                        ]
                    ),
                ),
                st.StructField("array", st.ArrayType(st.DayTimeIntervalType())),
                st.StructField("map", st.MapType(st.StringType(), st.VariantType())),
            ]
        )
        schema = declared_schema(native.jsonValue())
        assert schema.field("id").metadata == {
            b"quollara:spark_metadata": b'{"description": "key"}'
        }
        for name in ("nested", "array", "map"):
            assert b"quollara:unsupported" in (schema.field(name).metadata or {})
        assert schema.field("nested").type.field("ok").type == pa.int64()

    def test_collated_strings_are_not_silently_binary_strings(self) -> None:
        native: dict[str, Any] = {
            "fields": [
                {
                    "name": "s",
                    "type": "string",
                    "metadata": {"__COLLATIONS": {"s": "icu.UNICODE_CI"}},
                }
            ]
        }
        assert (
            b"collated"
            in (declared_schema(native).field("s").metadata or {})[
                b"quollara:unsupported"
            ]
        )
