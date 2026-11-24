from decimal import Decimal
from typing import Any

import polars as pl
import pyarrow as pa
import pytest

from quollara.core import arrow

INDICES = pa.array([2, 0], pa.uint32())


RUN_END_ENCODED: "pa.Array[Any]" = pa.RunEndEncodedArray.from_arrays(
    pa.array([2, 3], pa.int32()),
    pa.array(["a", None]),
    type=pa.run_end_encoded(pa.int32(), pa.string()),
)
"""Three values, a, a, and a missing one, which pyarrow cannot take."""


class TestIsList:
    @pytest.mark.parametrize(
        "dtype",
        [
            pa.list_(pa.int64()),
            pa.large_list(pa.int64()),
            pa.list_(pa.int64(), 2),
            pa.list_view(pa.int64()),
            pa.large_list_view(pa.int64()),
        ],
    )
    def test_accepts_ordered_list_families(self, dtype: pa.DataType) -> None:
        assert arrow.is_list(dtype)

    @pytest.mark.parametrize(
        "dtype", [pa.int64(), pa.struct([]), pa.map_(pa.string(), pa.int64())]
    )
    def test_rejects_other_nested_and_scalar_types(self, dtype: pa.DataType) -> None:
        assert not arrow.is_list(dtype)


class TestTake:
    @pytest.mark.parametrize(
        "array",
        [
            pa.array(["a", None, "c"], pa.string()),
            pa.array(["a", None, "c"], pa.string_view()),
            pa.array([b"a", None, b"c"], pa.binary_view()),
            pa.array(["a", None, "c"]).dictionary_encode(),
            pa.array([["a"], None, ["b", "c"]], pa.large_list(pa.string_view())),
            pa.array([["a"], None, ["b", "c"]], pa.list_(pa.string_view())),
            pa.array([["a", "b"], None, ["c", "d"]], pa.list_(pa.string_view(), 2)),
            pa.array(
                [{"k": "x"}, None, {"k": "y"}], pa.struct([("k", pa.string_view())])
            ),
            pa.array(
                [[("k", "v")], None, [("j", "w")]],
                pa.map_(pa.string_view(), pa.string_view()),
            ),
            pa.nulls(3),
            RUN_END_ENCODED,
            pa.StructArray.from_arrays([RUN_END_ENCODED], names=["r"]),
        ],
        ids=lambda a: str(a.type),
    )
    def test_keeps_the_exact_type(self, array: pa.Array) -> None:  # type: ignore[type-arg]
        table = pa.table({"c": array})

        taken = arrow.take(table, INDICES)

        assert taken.schema == table.schema
        assert taken.column("c").to_pylist() == [array[2].as_py(), array[0].as_py()]

    def test_works_on_polars_output_across_batches(self) -> None:
        frame = pl.DataFrame({"tags": [["a"], None, ["b"]], "s": ["a", None, "c"]})
        table = pa.Table.from_batches(pa.table(frame).to_batches(max_chunksize=1))

        taken = arrow.take(table, INDICES)

        assert taken.schema == table.schema
        assert taken.to_pylist() == [
            {"tags": ["b"], "s": "c"},
            {"tags": ["a"], "s": "a"},
        ]

    def test_keeps_the_schema_with_no_indices(self) -> None:
        table = pa.table(
            {"s": pa.array(["a", "b", "c"], pa.string_view()), "r": RUN_END_ENCODED}
        )

        taken = arrow.take(table, pa.array([], pa.uint32()))

        assert taken.schema == table.schema
        assert taken.num_rows == 0

    def test_takes_one_row_per_index_from_a_table_with_no_columns(self) -> None:
        table = pa.table({"c": [1, 2, 3]}, metadata={"source": "orders"})
        table = table.drop_columns(["c"])

        taken = arrow.take(table, pa.array([2, 0, 0], pa.uint32()))

        assert taken.schema == table.schema
        assert taken.schema.metadata == {b"source": b"orders"}
        assert taken.num_rows == 3


class TestWithoutColumns:
    @pytest.mark.parametrize("num_rows", [0, 1, 3])
    def test_has_the_rows_and_no_columns(self, num_rows: int) -> None:
        table = arrow.without_columns(num_rows)

        assert table.num_columns == 0
        assert table.num_rows == num_rows


class TestWithMetadata:
    @pytest.mark.parametrize(
        "table",
        [pa.table({"c": [1, 2, 3]}), pa.table({"c": [1, 2, 3]}).drop_columns(["c"])],
        ids=["columns", "no columns"],
    )
    def test_replaces_the_metadata_and_keeps_every_row(self, table: pa.Table) -> None:
        replaced = arrow.with_metadata(table, {b"source": b"orders"})

        assert replaced.schema.metadata == {b"source": b"orders"}
        assert replaced.num_rows == 3
        assert replaced.column_names == table.column_names


class TestDecimalType:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("12.50", pa.decimal128(4, 2)),
            ("1E+3", pa.decimal128(4, 0)),
            ("-0.001", pa.decimal128(3, 3)),
            ("9" * 38, pa.decimal128(38, 0)),
            ("9" * 39, None),
            ("NaN", None),
            ("-Infinity", None),
        ],
    )
    def test_holds_the_decimal_exactly_as_written(
        self, value: str, expected: pa.DataType | None
    ) -> None:
        assert arrow.decimal_type(Decimal(value)) == expected


class TestValueType:
    @pytest.mark.parametrize(
        "arrow_type",
        [
            pa.string(),
            pa.dictionary(pa.int32(), pa.string()),
            pa.run_end_encoded(pa.int32(), pa.string()),
        ],
        ids=str,
    )
    def test_looks_through_every_encoding(self, arrow_type: pa.DataType) -> None:
        assert arrow.value_type(arrow_type) == pa.string()


class TestInUtc:
    @pytest.mark.parametrize(
        ("arrow_type", "expected"),
        [
            (pa.timestamp("ms", "+05:30"), pa.timestamp("ms", "UTC")),
            (pa.timestamp("us", "America/Toronto"), pa.timestamp("us", "UTC")),
            (pa.timestamp("us"), pa.timestamp("us")),
            (pa.string(), pa.string()),
        ],
        ids=str,
    )
    def test_labels_zoned_timestamps_utc(
        self, arrow_type: pa.DataType, expected: pa.DataType
    ) -> None:
        assert arrow.in_utc(arrow_type) == expected


class TestAsDecimal128:
    @pytest.mark.parametrize(
        ("arrow_type", "expected"),
        [
            (pa.decimal256(38, 2), pa.decimal128(38, 2)),
            (pa.decimal256(39, 2), pa.decimal256(39, 2)),
            (pa.decimal128(10, 2), pa.decimal128(10, 2)),
        ],
        ids=str,
    )
    def test_narrows_a_decimal256_of_up_to_38_digits(
        self, arrow_type: pa.DataType, expected: pa.DataType
    ) -> None:
        assert arrow.as_decimal128(arrow_type) == expected


ARRAY_OF_INT4 = arrow.unsupported("tags", "int4[]", "postgres column 'tags' is int4[]")


class TestUnsupported:
    def test_holds_text_in_place_of_the_column_and_says_why(self) -> None:
        assert ARRAY_OF_INT4.type == pa.string()
        assert ARRAY_OF_INT4.metadata == {
            arrow.UNSUPPORTED: b"postgres column 'tags' is int4[]",
            arrow.ENGINE_TYPE: b"int4[]",
        }


class TestIsReadable:
    @pytest.mark.parametrize(
        "field",
        [
            pa.field("a", pa.int64()),
            pa.field("a", pa.json_()),
            pa.field("a", pa.struct([("b", pa.string())])),
        ],
        ids=str,
    )
    def test_reads_a_column_with_no_mark(self, field: "pa.Field[Any]") -> None:
        assert arrow.is_readable(field)

    @pytest.mark.parametrize(
        "field",
        [
            ARRAY_OF_INT4,
            pa.field("s", pa.struct([ARRAY_OF_INT4])),
            pa.field("l", pa.list_(ARRAY_OF_INT4)),
            pa.field("m", pa.map_(pa.field("k", pa.string(), False), ARRAY_OF_INT4)),  # type: ignore[call-overload]
        ],
        ids=["column", "struct field", "list item", "map value"],
    )
    def test_cannot_read_a_marked_column_or_one_that_holds_it(
        self, field: "pa.Field[Any]"
    ) -> None:
        assert not arrow.is_readable(field)
        assert arrow.unreadable_reason(field) == "postgres column 'tags' is int4[]"

    def test_has_no_reason_for_a_column_it_reads(self) -> None:
        assert arrow.unreadable_reason(pa.field("a", pa.int64())) is None


class TestReadable:
    def test_keeps_the_columns_it_can_read_in_order(self) -> None:
        schema = pa.schema(
            [pa.field("a", pa.int64()), ARRAY_OF_INT4, pa.field("b", pa.json_())]
        )

        assert [f.name for f in arrow.readable(schema)] == ["a", "b"]


class TestIsJson:
    @pytest.mark.parametrize(
        ("arrow_type", "json"),
        [
            (pa.json_(), True),
            (pa.json_(pa.large_string()), True),
            (pa.dictionary(pa.int32(), pa.json_()), True),  # type: ignore[call-overload]
            (pa.string(), False),
            (pa.struct([("a", pa.json_())]), False),
        ],
        ids=str,
    )
    def test_is_arrows_json_type_alone(
        self, arrow_type: pa.DataType, json: bool
    ) -> None:
        assert arrow.is_json(arrow_type) is json


class TestTypeName:
    @pytest.mark.parametrize(
        ("arrow_type", "name"),
        [
            (pa.json_(), "json"),
            (pa.list_(pa.json_()), "list<item: json>"),
            (pa.int64(), "int64"),
            (pa.timestamp("us", "UTC"), "timestamp[us, tz=UTC]"),
        ],
        ids=str,
    )
    def test_is_arrows_name_with_json_as_json(
        self, arrow_type: pa.DataType, name: str
    ) -> None:
        assert arrow.type_name(arrow_type) == name


class TestFieldTypeName:
    def test_names_a_column_it_reads_by_its_type(self) -> None:
        assert arrow.field_type_name(pa.field("p", pa.json_())) == "json"

    def test_names_a_column_it_cannot_read_by_its_engines_type(self) -> None:
        assert arrow.field_type_name(ARRAY_OF_INT4) == "unsupported: int4[]"

    def test_names_a_container_without_an_engine_type_by_its_arrow_type(self) -> None:
        field = pa.field("s", pa.struct([ARRAY_OF_INT4]))

        assert arrow.field_type_name(field) == "unsupported: struct<tags: string>"
