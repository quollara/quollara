import polars as pl
import pyarrow as pa
import pytest

from quollara.core import arrow

INDICES = pa.array([2, 0], pa.uint32())


class TestTake:
    @pytest.mark.parametrize(
        "array",
        [
            pa.array(["a", None, "c"], pa.string()),
            pa.array(["a", None, "c"], pa.string_view()),
            pa.array([b"a", None, b"c"], pa.binary_view()),
            pa.array(["a", None, "c"]).dictionary_encode(),
            pa.array([["a"], None, ["b", "c"]], pa.large_list(pa.string_view())),
            pa.array(
                [{"k": "x"}, None, {"k": "y"}], pa.struct([("k", pa.string_view())])
            ),
            pa.array(
                [[("k", "v")], None, [("j", "w")]],
                pa.map_(pa.string_view(), pa.string_view()),
            ),
            pa.nulls(3),
        ],
        ids=lambda a: str(a.type),
    )
    def test_take_keeps_the_exact_type(self, array: pa.Array) -> None:  # type: ignore[type-arg]
        table = pa.table({"c": array})

        taken = arrow.take(table, INDICES)

        assert taken.schema == table.schema
        assert taken.column("c").to_pylist() == [array[2].as_py(), array[0].as_py()]

    def test_take_works_on_polars_output_across_batches(self) -> None:
        frame = pl.DataFrame({"tags": [["a"], None, ["b"]], "s": ["a", None, "c"]})
        table = pa.Table.from_batches(pa.table(frame).to_batches(max_chunksize=1))

        taken = arrow.take(table, INDICES)

        assert taken.schema == table.schema
        assert taken.to_pylist() == [
            {"tags": ["b"], "s": "c"},
            {"tags": ["a"], "s": "a"},
        ]

    def test_take_with_no_indices_keeps_the_schema(self) -> None:
        table = pa.table({"s": pa.array(["a"], pa.string_view())})

        taken = arrow.take(table, pa.array([], pa.uint32()))

        assert taken.schema == table.schema
        assert taken.num_rows == 0
