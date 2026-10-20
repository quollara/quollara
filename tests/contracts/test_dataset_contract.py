"""Behavior every Dataset must have, whatever its source.

Each new source adds a factory to DATASET_CASES.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import pytest

from quollara.core.dataset import Dataset, Snapshot
from quollara.sources import File, InMemory

TABLE = pa.table(
    {
        "Licence No.": ["B02-4741962", "B02-4728645", None],
        "Ward": [5, None, 25],
    }
)
ROWS = TABLE.to_pylist()


def multi_batch_reader() -> pa.RecordBatchReader:
    return pa.RecordBatchReader.from_batches(
        TABLE.schema, TABLE.to_batches(max_chunksize=2)
    )


@dataclass(frozen=True)
class DatasetCase:
    dataset: Dataset
    expected_rows: list[dict[str, Any]]


def csv_file(directory: Path) -> DatasetCase:
    path = directory / "licences.csv"
    pacsv.write_csv(TABLE, path)
    return DatasetCase(File(path, schema={"Ward": pa.int64()}), ROWS)


def parquet_file(directory: Path) -> DatasetCase:
    path = directory / "licences.parquet"
    pq.write_table(TABLE, path)
    return DatasetCase(File(path), ROWS)


# Each factory receives an empty directory it may write files into.
DATASET_CASES: dict[str, Callable[[Path], DatasetCase]] = {
    "in_memory_arrow_table": lambda _: DatasetCase(InMemory(TABLE), ROWS),
    "in_memory_multi_batch_reader": lambda _: DatasetCase(
        InMemory(multi_batch_reader()), ROWS
    ),
    "in_memory_polars": lambda _: DatasetCase(InMemory(pl.DataFrame(TABLE)), ROWS),
    "in_memory_pandas": lambda _: DatasetCase(InMemory(TABLE.to_pandas()), ROWS),
    "in_memory_dict": lambda _: DatasetCase(InMemory(TABLE.to_pydict()), ROWS),
    "file_csv": csv_file,
    "file_parquet": parquet_file,
}


@pytest.fixture(params=sorted(DATASET_CASES))
def case(request: pytest.FixtureRequest, tmp_path: Path) -> DatasetCase:
    return DATASET_CASES[request.param](tmp_path)


def test_name_is_a_non_empty_string(case: DatasetCase) -> None:
    assert isinstance(case.dataset.name, str)
    assert case.dataset.name


def test_a_snapshot_holds_all_of_the_source_data(case: DatasetCase) -> None:
    snapshot = case.dataset.snapshot()

    assert isinstance(snapshot, Snapshot)
    assert isinstance(snapshot.table, pa.Table)
    assert snapshot.table.to_pylist() == case.expected_rows


def test_snapshots_of_unchanged_data_are_equal(case: DatasetCase) -> None:
    first = case.dataset.snapshot()
    second = case.dataset.snapshot()

    assert first.table.schema == second.table.schema
    assert first.table.equals(second.table)
    assert first.info.source == second.info.source
    assert first.info.sha256 == second.info.sha256


def test_a_snapshot_says_where_its_data_came_from_and_when(case: DatasetCase) -> None:
    before = datetime.now(UTC)
    info = case.dataset.snapshot().info
    after = datetime.now(UTC)

    assert info.source
    assert before <= info.taken_at <= after
