from dataclasses import FrozenInstanceError
from pathlib import Path

import pyarrow as pa
import pytest

from quollara.core.format import Format, ReadResult
from quollara.core.parse import Declared
from quollara.formats import Csv, Parquet


class TestReadResult:
    def test_preserves_the_table_and_copies_metadata(self) -> None:
        table = pa.table({"value": [1, 2]})
        details = {"reader": "custom"}
        result = ReadResult(table, details)
        details["reader"] = "changed"

        assert result.table is table
        assert result.details == {"reader": "custom"}
        with pytest.raises(TypeError):
            result.details["reader"] = "changed"  # type: ignore[index]
        with pytest.raises(FrozenInstanceError):
            result.table = pa.table({})  # type: ignore[misc]

    def test_metadata_has_nonempty_string_keys_and_string_values(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            ReadResult(pa.table({}), {"": "value"})
        with pytest.raises(TypeError, match="strings to strings"):
            ReadResult(pa.table({}), {"value": 2})  # type: ignore[dict-item]
        with pytest.raises(TypeError, match="strings to strings"):
            ReadResult(pa.table({}), {2: "value"})  # type: ignore[dict-item]

    def test_declared_columns_are_copied_and_must_be_text(self) -> None:
        declared = {"ward": Declared(pa.int64())}
        result = ReadResult(pa.table({"ward": ["5"]}), declared=declared)
        declared["ward"] = Declared(pa.int8())

        assert result.declared == {"ward": Declared(pa.int64())}
        with pytest.raises(TypeError, match="is not a text column"):
            ReadResult(pa.table({"ward": [5]}), declared={"ward": Declared(pa.int64())})
        with pytest.raises(TypeError, match="is not a text column"):
            ReadResult(pa.table({}), declared={"ward": Declared(pa.int64())})


class TestFormat:
    def test_accepts_independent_custom_readers(self) -> None:
        class CustomFormat:
            def read(self, path: Path) -> ReadResult:
                table = pa.table({"payload": [path.read_text()]})
                return ReadResult(table)

        assert isinstance(CustomFormat(), Format)
        assert isinstance(Csv(), Format)
        assert isinstance(Parquet(), Format)
        assert not isinstance(object(), Format)
