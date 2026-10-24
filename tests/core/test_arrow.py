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
