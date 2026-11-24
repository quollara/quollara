"""Files in Google Cloud Storage: an emulator, and one real bucket.

QUOLLARA_GCS_EMULATOR points at fake-gcs-server (``http://127.0.0.1:4443``);
QUOLLARA_GCS_BUCKET names a real bucket that Application Default
Credentials can write to. Each test writes under a new prefix and removes
it.
"""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq
import pytest

import quollara as qa
from quollara.layouts import Hive
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import File, Folder

pytestmark = pytest.mark.gcs


def put(filesystem: pafs.FileSystem, path: str, data: bytes) -> None:
    with filesystem.open_output_stream(path) as out:
        out.write(data)


def parquet(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink)
    return bytes(sink.getvalue().to_pybytes())


@pytest.fixture
def emulated(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[pafs.FileSystem, str]]:
    """A new bucket in the emulator, with gs:// URIs pointed at it."""
    endpoint = os.environ.get("QUOLLARA_GCS_EMULATOR")
    if not endpoint:
        pytest.skip("set QUOLLARA_GCS_EMULATOR for live GCS emulator tests")
    monkeypatch.setenv("CLOUD_STORAGE_EMULATOR_ENDPOINT", endpoint)
    host = endpoint.split("://", 1)[1]
    filesystem = pafs.GcsFileSystem(
        anonymous=True, endpoint_override=host, scheme="http", project_id="test"
    )
    bucket = f"quollara-{uuid.uuid4().hex[:12]}"
    filesystem.create_dir(bucket)
    try:
        yield filesystem, bucket
    finally:
        # The emulator goes with its container; its objects go now, one by
        # one, as it does not take Arrow's deletion of a whole prefix.
        for info in filesystem.get_file_info(pafs.FileSelector(bucket, recursive=True)):
            if info.type == pafs.FileType.File:
                filesystem.delete_file(info.path)


@pytest.fixture
def real() -> Iterator[tuple[pafs.FileSystem, str]]:
    """A new prefix in the real bucket, removed afterwards."""
    bucket = os.environ.get("QUOLLARA_GCS_BUCKET")
    if not bucket:
        pytest.skip("set QUOLLARA_GCS_BUCKET for live GCS tests")
    filesystem, _ = pafs.FileSystem.from_uri(f"gs://{bucket}")
    prefix = f"{bucket}/quollara-{uuid.uuid4().hex[:12]}"
    try:
        yield filesystem, prefix
    finally:
        # A store has no folders: removing what is under the prefix is all.
        filesystem.delete_dir_contents(prefix, missing_dir_ok=True)


class TestGcs:
    def test_a_folder_delivery_in_the_emulator(
        self, emulated: tuple[pafs.FileSystem, str]
    ) -> None:
        filesystem, bucket = emulated
        put(
            filesystem,
            f"{bucket}/holdings/file_date=2026-11-12/part-0.parquet",
            parquet(pa.table({"account_id": ["A1", "A2"]})),
        )
        holdings = Folder(
            f"gs://{bucket}/holdings/",
            format="parquet",
            layout=Hive(file_date=pa.date32()),
        )

        def delivered(day: date) -> qa.RunResult:
            return qa.run(
                qa.Suite(
                    "holdings",
                    dataset=holdings,
                    delivery=qa.Delivery(
                        availability=qa.delivery.FilePartition(file_date=day)
                    ),
                    checks=[qa.rules.NotNull("account_id")],
                ),
                runtime=PolarsRuntime(),
            )

        there, missing = delivered(date(2026, 11, 12)), delivered(date(2026, 11, 13))

        assert there.status is qa.Status.PASSED
        assert there.row_count == 2
        assert missing.delivery is not None
        assert missing.delivery.availability.message == (
            f"no folder gs://{bucket}/holdings/file_date=2026-11-13/"
        )

    def test_a_file_in_a_real_bucket(self, real: tuple[pafs.FileSystem, str]) -> None:
        filesystem, prefix = real
        put(filesystem, f"{prefix}/prices.csv", b"isin,price\nXS1,1.5\n")
        since = datetime.now(UTC) - timedelta(hours=1)

        def delivered(uri: str) -> qa.RunResult:
            return qa.run(
                qa.Suite(
                    "prices",
                    dataset=File(uri),
                    delivery=qa.Delivery(
                        availability=qa.delivery.FileChangedSince(since)
                    ),
                    checks=[qa.rules.NotNull("isin")],
                ),
                runtime=PolarsRuntime(),
            )

        there = delivered(f"gs://{prefix}/prices.csv")
        missing = delivered(f"gcs://{prefix}/missing.csv")

        assert there.status is qa.Status.PASSED
        assert there.delivery is not None
        assert there.source is not None
        assert there.source.files[0].size == 19
        assert there.source.files[0].sha256 == there.source.fingerprint
        assert missing.delivery is not None
        assert missing.delivery.availability.message == (
            f"no file gcs://{prefix}/missing.csv"
        )
