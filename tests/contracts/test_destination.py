from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import polars as pl
import pyarrow as pa
import pytest
from support.results import a_run
from support.s3 import LocalS3

from quollara.core.export import FailingRows
from quollara.export import Destination, Memory, Parquet, ParquetDataset
from quollara.sources import InMemory


@dataclass(frozen=True)
class Places:
    """Where a destination may keep rows: an empty directory, and local S3."""

    directory: Path
    s3: LocalS3


def parquet_on_s3(places: Places) -> Destination:
    path = f"{places.s3.new_bucket()}/failures/orders.parquet"
    return Parquet(path, filesystem=places.s3.filesystem)


def dataset_on_s3(places: Places) -> Destination:
    root = f"{places.s3.new_bucket()}/quality/orders"
    return ParquetDataset(root, filesystem=places.s3.filesystem)


DESTINATIONS: dict[str, Callable[[Places], Destination]] = {
    "memory": lambda _: Memory(),
    "parquet_local": lambda p: Parquet(p.directory / "failures" / "orders.parquet"),
    "parquet_s3": parquet_on_s3,
    "parquet_dataset_local": lambda p: ParquetDataset(p.directory / "quality"),
    "parquet_dataset_s3": dataset_on_s3,
}


@pytest.fixture(params=sorted(DESTINATIONS))
def destination(
    request: pytest.FixtureRequest, tmp_path: Path, s3: LocalS3
) -> Destination:
    return DESTINATIONS[request.param](Places(tmp_path, s3))


ORDERS = pa.table({"order_id": [1, 2, 3], "sku": ["A-1", None, "bad"]})


FAILING = FailingRows(
    rows=ORDERS,
    indices={
        "not_null:sku": pa.array([1], pa.uint32()),
        "matches:sku": pa.array([2], pa.uint32()),
        "unique:order_id": pa.array([], pa.uint32()),
    },
)


class TestFailingRowDestination:
    def test_reading_back_gives_every_failing_row_once_with_its_checks(
        self,
        destination: Destination,
    ) -> None:
        destination.receive(a_run("run-1"), FAILING)

        assert destination.run_id == "run-1"
        assert destination.check_ids == (
            "not_null:sku",
            "matches:sku",
            "unique:order_id",
        )
        assert destination.all().equals(FAILING.combined())
        for check_id in FAILING.check_ids:
            assert destination.for_check(check_id).equals(FAILING.for_check(check_id))

    def test_rows_keep_the_datasets_exact_schema(
        self, destination: Destination
    ) -> None:
        # Arrow exported by Polars uses view types.
        frame = pl.DataFrame({"sku": ["A-1", None], "tags": [["x"], None]})
        rows = InMemory(frame).snapshot().table
        failing = FailingRows(rows=rows, indices={"not_null:sku": pa.array([1])})

        destination.receive(a_run("run-1"), failing)

        assert destination.for_check("not_null:sku").schema == rows.schema
        assert destination.all().schema == failing.combined().schema

    def test_a_dataset_column_named_failed_checks_is_kept(
        self,
        destination: Destination,
    ) -> None:
        rows = pa.table({"failed_checks": ["the dataset's own"]})
        failing = FailingRows(rows=rows, indices={"not_null:x": pa.array([0])})

        destination.receive(a_run("run-1"), failing)

        assert destination.all().to_pylist() == [
            {"failed_checks": "the dataset's own", "_failed_checks": ["not_null:x"]}
        ]

    def test_a_run_that_captured_nothing_holds_no_rows(
        self, destination: Destination
    ) -> None:
        destination.receive(a_run("run-1"), FailingRows.none())

        assert destination.run_id == "run-1"
        assert destination.check_ids == ()
        assert destination.all().num_rows == 0

    def test_a_later_run_replaces_the_rows(self, destination: Destination) -> None:
        destination.receive(a_run("run-1"), FAILING)
        later = FailingRows(rows=ORDERS.slice(0, 1), indices={"x:y": pa.array([0])})

        destination.receive(a_run("run-2"), later)

        assert destination.run_id == "run-2"
        assert destination.check_ids == ("x:y",)
        assert destination.all().equals(later.combined())

    def test_reading_before_any_run_raises_lookup_error(
        self, destination: Destination
    ) -> None:
        with pytest.raises(LookupError, match="pass this destination to"):
            destination.all()
        with pytest.raises(LookupError, match="pass this destination to"):
            destination.for_check("not_null:sku")
        assert destination.check_ids == ()
        assert destination.run_id is None

    def test_the_location_names_where_rows_are_kept(
        self, destination: Destination
    ) -> None:
        assert isinstance(destination.location, str)
        assert destination.location
