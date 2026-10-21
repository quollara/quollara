import gzip
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quollara.core.errors import SourceError
from quollara.formats import Csv, Parquet


def test_parquet_preserves_types_values_and_metadata(tmp_path: Path) -> None:
    table = pa.table(
        {"id": [1, None], "date": [date(2026, 10, 20), None]}
    ).replace_schema_metadata({b"source": b"example"})
    path = tmp_path / "payload"
    pq.write_table(table, path)

    result = Parquet().read(path)

    assert result.table.equals(table, check_metadata=True)
    assert result.data_record_count == 2
    assert result.details == {"format": "parquet"}


def test_empty_parquet_has_zero_data_records(tmp_path: Path) -> None:
    path = tmp_path / "payload"
    table = pa.table({"id": pa.array([], type=pa.int64())})
    pq.write_table(table, path)

    result = Parquet().read(path)

    assert result.data_record_count == 0
    assert result.table.schema == table.schema


@pytest.mark.parametrize("payload", [b"not parquet", gzip.compress(b"id\n1\n")])
def test_invalid_or_compressed_parquet_is_a_source_error(
    tmp_path: Path, payload: bytes
) -> None:
    path = tmp_path / "payload"
    path.write_bytes(payload)

    with pytest.raises(SourceError):
        Parquet().read(path)


@pytest.mark.parametrize("reader", [Csv(), Csv(mode="records"), Parquet()])
def test_missing_payload_is_a_source_error(
    tmp_path: Path, reader: Csv | Parquet
) -> None:
    with pytest.raises(SourceError, match="could not read the payload"):
        reader.read(tmp_path / "missing")
