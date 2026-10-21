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
from support.ckan import FakeCkanPortal
from support.web import LocalWebServer, Response

from quollara.core.dataset import Dataset, Snapshot
from quollara.formats import Csv
from quollara.sources import Ckan, File, InMemory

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


@dataclass(frozen=True)
class Places:
    """Where a case may put its data: an empty directory, and a web server."""

    directory: Path
    web: LocalWebServer


def csv_bytes() -> bytes:
    sink = pa.BufferOutputStream()
    pacsv.write_csv(TABLE, sink)
    return sink.getvalue().to_pybytes()


def parquet_bytes() -> bytes:
    sink = pa.BufferOutputStream()
    pq.write_table(TABLE, sink)
    return sink.getvalue().to_pybytes()


def csv_file(places: Places) -> DatasetCase:
    path = places.directory / "licences.csv"
    path.write_bytes(csv_bytes())
    return DatasetCase(File(path, schema={"Ward": pa.int64()}), ROWS)


def parquet_file(places: Places) -> DatasetCase:
    path = places.directory / "licences.parquet"
    path.write_bytes(parquet_bytes())
    return DatasetCase(File(path), ROWS)


def csv_records(places: Places) -> DatasetCase:
    path = places.directory / "records.csv"
    path.write_text("id\n1,extra\n")
    rows = [
        {
            "record_number": 1,
            "line_start": 1,
            "line_end": 1,
            "is_header": True,
            "raw_text": "id\n",
            "cells": ["id"],
            "field_count": 1,
            "expected_fields": 1,
            "parse_status": "ok",
        },
        {
            "record_number": 2,
            "line_start": 2,
            "line_end": 2,
            "is_header": False,
            "raw_text": "1,extra\n",
            "cells": ["1", "extra"],
            "field_count": 2,
            "expected_fields": 1,
            "parse_status": "field_count_mismatch",
        },
    ]
    return DatasetCase(File(path, format=Csv(mode="records")), rows)


def csv_url(places: Places) -> DatasetCase:
    url = places.web.serve("/licences.csv", Response(csv_bytes()))
    return DatasetCase(File(url, schema={"Ward": pa.int64()}), ROWS)


def parquet_url(places: Places) -> DatasetCase:
    url = places.web.serve("/licences.parquet", Response(parquet_bytes()))
    return DatasetCase(File(url), ROWS)


def ckan_file(places: Places) -> DatasetCase:
    portal = FakeCkanPortal(places.web)
    portal.add_file(
        "licences", "file-1", csv_bytes(), name="Licences", file_format="CSV"
    )
    resource = Ckan(portal.url).resource("file-1", schema={"Ward": pa.int64()})
    return DatasetCase(resource, ROWS)


def ckan_table(places: Places) -> DatasetCase:
    portal = FakeCkanPortal(places.web)
    portal.add_table(
        "licences",
        "table-1",
        name="Licences",
        fields=[("Licence No.", "text"), ("Ward", "int4")],
        rows=[tuple(row.values()) for row in ROWS],
    )
    return DatasetCase(Ckan(portal.url).resource("table-1"), ROWS)


DATASET_CASES: dict[str, Callable[[Places], DatasetCase]] = {
    "in_memory_arrow_table": lambda _: DatasetCase(InMemory(TABLE), ROWS),
    "in_memory_multi_batch_reader": lambda _: DatasetCase(
        InMemory(multi_batch_reader()), ROWS
    ),
    "in_memory_polars": lambda _: DatasetCase(InMemory(pl.DataFrame(TABLE)), ROWS),
    "in_memory_pandas": lambda _: DatasetCase(InMemory(TABLE.to_pandas()), ROWS),
    "in_memory_dict": lambda _: DatasetCase(InMemory(TABLE.to_pydict()), ROWS),
    "file_csv": csv_file,
    "file_parquet": parquet_file,
    "csv_records": csv_records,
    "file_csv_over_http": csv_url,
    "file_parquet_over_http": parquet_url,
    "ckan_file_resource": ckan_file,
    "ckan_datastore_table": ckan_table,
}


@pytest.fixture(params=sorted(DATASET_CASES))
def case(
    request: pytest.FixtureRequest, tmp_path: Path, web_server: LocalWebServer
) -> DatasetCase:
    return DATASET_CASES[request.param](Places(tmp_path, web_server))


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
