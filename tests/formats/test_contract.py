from dataclasses import FrozenInstanceError
from pathlib import Path

import pyarrow as pa
import pytest

from quollara.core.format import Format, ReadResult
from quollara.formats import Csv, Parquet


def test_read_result_preserves_the_table_and_copies_metadata() -> None:
    table = pa.table({"value": [1, 2]})
    details = {"reader": "custom"}
    result = ReadResult(table, 2, details)
    details["reader"] = "changed"

    assert result.table is table
    assert result.data_record_count == 2
    assert result.details == {"reader": "custom"}
    with pytest.raises(TypeError):
        result.details["reader"] = "changed"  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        result.data_record_count = 3  # type: ignore[misc]


def test_record_count_is_independent_of_output_table_length() -> None:
    result = ReadResult(pa.table({"is_header": [True]}), 0)

    assert result.table.num_rows == 1
    assert result.data_record_count == 0


@pytest.mark.parametrize("count", [-1, -10])
def test_negative_record_count_is_rejected(count: int) -> None:
    with pytest.raises(ValueError, match="non-negative"):
        ReadResult(pa.table({}), count)


@pytest.mark.parametrize("count", [1.5, "2", True, None])
def test_non_integer_record_count_is_rejected(count: object) -> None:
    with pytest.raises(TypeError, match="integer"):
        ReadResult(pa.table({}), count)  # type: ignore[arg-type]


def test_metadata_has_nonempty_string_keys_and_string_values() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        ReadResult(pa.table({}), 0, {"": "value"})
    with pytest.raises(TypeError, match="strings to strings"):
        ReadResult(pa.table({}), 0, {"value": 2})  # type: ignore[dict-item]
    with pytest.raises(TypeError, match="strings to strings"):
        ReadResult(pa.table({}), 0, {2: "value"})  # type: ignore[dict-item]


def test_format_protocol_accepts_independent_custom_readers() -> None:
    class CustomFormat:
        def read(self, path: Path) -> ReadResult:
            table = pa.table({"payload": [path.read_text()]})
            return ReadResult(table, 1)

    assert isinstance(CustomFormat(), Format)
    assert isinstance(Csv(), Format)
    assert isinstance(Parquet(), Format)
    assert not isinstance(object(), Format)
