import gzip
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quollara.core.errors import ErrorType, SourceError
from quollara.formats import Csv, Parquet


class TestParquet:
    def test_preserves_types_values_and_metadata(self, tmp_path: Path) -> None:
        table = pa.table(
            {"id": [1, None], "date": [date(2026, 10, 20), None]}
        ).replace_schema_metadata({b"source": b"example"})
        path = tmp_path / "payload"
        pq.write_table(table, path)

        result = Parquet().read(path)

        assert result.table.equals(table, check_metadata=True)
        assert result.table.num_rows == 2
        assert result.details == {"format": "parquet"}

    def test_empty_parquet_has_zero_data_records(self, tmp_path: Path) -> None:
        path = tmp_path / "payload"
        table = pa.table({"id": pa.array([], type=pa.int64())})
        pq.write_table(table, path)

        result = Parquet().read(path)

        assert result.table.num_rows == 0
        assert result.table.schema == table.schema

    @pytest.mark.parametrize(
        ("payload", "error_type"),
        [
            pytest.param(b"not parquet", ErrorType.INVALID_DATA, id="not-parquet"),
            pytest.param(
                gzip.compress(b"id\n1\n", mtime=0), ErrorType.NOT_SUPPORTED, id="gzip"
            ),
        ],
    )
    def test_invalid_or_compressed_parquet_is_a_source_error(
        self, tmp_path: Path, payload: bytes, error_type: ErrorType
    ) -> None:
        path = tmp_path / "payload"
        path.write_bytes(payload)

        with pytest.raises(SourceError) as raised:
            Parquet().read(path)

        assert raised.value.error_type == error_type
        assert str(path) not in str(raised.value)

    @pytest.mark.parametrize("reader", [Csv(), Parquet()])
    def test_missing_payload_is_a_source_error(
        self, tmp_path: Path, reader: Csv | Parquet
    ) -> None:
        with pytest.raises(SourceError, match="could not read the payload"):
            reader.read(tmp_path / "missing")
