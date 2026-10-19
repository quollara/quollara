"""Behavior every Dataset must have, whatever its source.

Each new source adds a factory to DATASET_CASES.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import polars as pl
import pyarrow as pa
import pytest

from quollara.core.dataset import Dataset
from quollara.sources import InMemory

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


DATASET_CASES: dict[str, Callable[[], DatasetCase]] = {
    "in_memory_arrow_table": lambda: DatasetCase(InMemory(TABLE), ROWS),
    "in_memory_multi_batch_reader": lambda: DatasetCase(
        InMemory(multi_batch_reader()), ROWS
    ),
    "in_memory_polars": lambda: DatasetCase(InMemory(pl.DataFrame(TABLE)), ROWS),
    "in_memory_pandas": lambda: DatasetCase(InMemory(TABLE.to_pandas()), ROWS),
    "in_memory_dict": lambda: DatasetCase(InMemory(TABLE.to_pydict()), ROWS),
}


@pytest.fixture(params=sorted(DATASET_CASES))
def case(request: pytest.FixtureRequest) -> DatasetCase:
    return DATASET_CASES[request.param]()


def test_name_is_a_non_empty_string(case: DatasetCase) -> None:
    assert isinstance(case.dataset.name, str)
    assert case.dataset.name


def test_read_returns_a_record_batch_reader(case: DatasetCase) -> None:
    assert isinstance(case.dataset.read(), pa.RecordBatchReader)


def test_reads_are_repeatable(case: DatasetCase) -> None:
    first = case.dataset.read().read_all()
    second = case.dataset.read().read_all()

    assert first.schema == second.schema
    assert first.equals(second)


def test_reads_return_the_source_data(case: DatasetCase) -> None:
    assert case.dataset.read().read_all().to_pylist() == case.expected_rows
