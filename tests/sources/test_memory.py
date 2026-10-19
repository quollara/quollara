import pandas as pd
import pyarrow as pa
import pytest

from quollara.sources import InMemory


def test_later_changes_to_the_input_are_not_seen() -> None:
    frame = pd.DataFrame({"Ward": [5, 25]})
    dataset = InMemory(frame)

    frame.loc[0, "Ward"] = 99

    assert dataset.read().read_all().column("Ward").to_pylist() == [5, 25]


def test_one_shot_reader_input_can_be_read_repeatedly() -> None:
    table = pa.table({"Ward": [5, 25, 1]})
    reader = pa.RecordBatchReader.from_batches(table.schema, table.to_batches())
    dataset = InMemory(reader)

    assert dataset.read().read_all().num_rows == 3
    assert dataset.read().read_all().num_rows == 3


def test_record_batches_are_preserved() -> None:
    table = pa.table({"Ward": [5, 25, 1]})
    reader = pa.RecordBatchReader.from_batches(
        table.schema, table.to_batches(max_chunksize=2)
    )

    batches = list(InMemory(reader).read())

    assert [batch.num_rows for batch in batches] == [2, 1]


def test_empty_table_reads_as_schema_without_rows() -> None:
    table = pa.table({"Ward": pa.array([], type=pa.int64())})

    read = InMemory(table).read().read_all()

    assert read.schema == table.schema
    assert read.num_rows == 0


def test_unsupported_input_raises_type_error() -> None:
    with pytest.raises(TypeError, match="InMemory cannot read int"):
        InMemory(42)  # type: ignore[arg-type]


def test_columns_of_different_lengths_raise_value_error() -> None:
    with pytest.raises(ValueError, match="length"):
        InMemory({"a": [1, 2], "b": [1]})


def test_name_defaults_to_in_memory() -> None:
    assert InMemory({"a": [1]}).name == "in_memory"


def test_empty_name_raises_value_error() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        InMemory({"a": [1]}, name="")


def test_repr_summarizes_name_and_shape() -> None:
    dataset = InMemory({"a": [1, 2], "b": [3, 4]}, name="licences")

    assert repr(dataset) == "InMemory(name='licences', rows=2, columns=2)"
