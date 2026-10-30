from typing import Any

import pandas as pd
import pyarrow as pa
import pytest

from quollara.core.errors import ErrorType, SourceError
from quollara.core.result import Consistency, SourceKind
from quollara.sources import InMemory


class TestInMemory:
    def test_each_snapshot_sees_the_object_as_it_is_then(self) -> None:
        frame = pd.DataFrame({"Ward": [5, 25]})
        dataset = InMemory(frame)
        first = dataset.snapshot().table.column("Ward").to_pylist()

        frame.loc[0, "Ward"] = 6

        assert first == [5, 25]
        assert dataset.snapshot().table.column("Ward").to_pylist() == [6, 25]

    def test_creating_a_dataset_from_a_dataframe_copies_nothing(self) -> None:
        frame = pd.DataFrame({"Ward": range(100_000), "Licence No.": "B02-4741962"})
        before = pa.total_allocated_bytes()

        InMemory(frame)

        assert pa.total_allocated_bytes() == before

    def test_one_shot_reader_input_can_be_snapshotted_repeatedly(self) -> None:
        table = pa.table({"Ward": [5, 25, 1]})
        reader = pa.RecordBatchReader.from_batches(table.schema, table.to_batches())
        dataset = InMemory(reader)

        assert dataset.snapshot().table.num_rows == 3
        assert dataset.snapshot().table.num_rows == 3

    def test_record_batches_are_preserved(self) -> None:
        table = pa.table({"Ward": [5, 25, 1]})
        reader = pa.RecordBatchReader.from_batches(
            table.schema, table.to_batches(max_chunksize=2)
        )

        batches = InMemory(reader).snapshot().table.to_batches()

        assert [batch.num_rows for batch in batches] == [2, 1]

    def test_empty_table_is_a_snapshot_with_a_schema_and_no_rows(self) -> None:
        table = pa.table({"Ward": pa.array([], type=pa.int64())})

        snapshot = InMemory(table).snapshot().table

        assert snapshot.schema == table.schema
        assert snapshot.num_rows == 0

    def test_unsupported_input_raises_type_error_at_creation(self) -> None:
        with pytest.raises(TypeError, match="InMemory cannot read int"):
            InMemory(42)  # type: ignore[arg-type]

    def test_malformed_mapping_raises_value_error_at_creation(self) -> None:
        with pytest.raises(ValueError, match="length"):
            InMemory({"a": [1, 2], "b": [1]})

    def test_data_arrow_cannot_convert_raises_source_error_on_snapshot(self) -> None:
        dataset = InMemory(pd.DataFrame({"Ward": [5, "five"]}), name="licences")

        with pytest.raises(SourceError) as raised:
            dataset.snapshot()

        # Arrow's message quotes the values.
        assert str(raised.value) == (
            "could not convert the DataFrame to Arrow (ArrowInvalid)"
        )
        assert raised.value.error_type == ErrorType.NOT_SUPPORTED

    @pytest.mark.parametrize(
        ("data", "source"),
        [
            (pd.DataFrame({"a": [1]}), "in-memory DataFrame"),
            ({"a": [1]}, "in-memory dict"),
            (pa.table({"a": [1]}), "in-memory Table"),
        ],
        ids=["dataframe", "dict", "table"],
    )
    def test_snapshot_records_the_kind_of_object_and_nothing_it_cannot_know(
        self, data: Any, source: str
    ) -> None:
        info = InMemory(data).snapshot().info

        assert info.source == source
        assert info.source_kind is SourceKind.IN_MEMORY
        assert info.consistency is Consistency.SHARED_MEMORY
        assert info.data_as_of == info.taken_at
        assert info.modified_at is None
        assert info.fingerprint is None
        assert info.fingerprint_kind is None
        assert info.fingerprint_covers is None
        assert info.engine_version is None

    def test_name_defaults_to_in_memory(self) -> None:
        assert InMemory({"a": [1]}).name == "in_memory"

    def test_empty_name_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            InMemory({"a": [1]}, name="")

    def test_repr_shows_name_and_type_of_data(self) -> None:
        dataset = InMemory(pd.DataFrame({"a": [1]}), name="licences")

        assert repr(dataset) == "InMemory(name='licences', data=DataFrame)"
