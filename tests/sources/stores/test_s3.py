import pyarrow.fs as pafs
import pytest
from support.s3 import LocalS3

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import File
from quollara.sources.stores import S3

pytestmark = pytest.mark.s3


class TestS3:
    def test_s3a_names_the_same_bucket_and_key(self, s3: LocalS3) -> None:
        bucket = s3.new_bucket()
        with s3.filesystem.open_output_stream(f"{bucket}/raw/prices.csv") as out:
            out.write(b"isin,price\nXS1,1.5\n")

        snapshot = File(f"s3a://{bucket}/raw/prices.csv").snapshot()

        assert snapshot.table.to_pylist() == [{"isin": "XS1", "price": "1.5"}]
        assert snapshot.info.name == f"s3a://{bucket}/raw/prices.csv"

    def test_a_missing_s3a_file_is_not_there(self, s3: LocalS3) -> None:
        bucket = s3.new_bucket()
        suite = qa.Suite(
            "prices",
            dataset=File(f"s3a://{bucket}/prices.csv"),
            delivery=qa.Delivery(availability=qa.delivery.File()),
            checks=[],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.delivery is not None
        assert result.delivery.availability.message == (
            f"no file s3a://{bucket}/prices.csv"
        )

    def test_reaches_the_bucket_and_key(self, s3: LocalS3) -> None:
        filesystem, path = S3().reach("s3a://lake/raw/a.csv")

        assert isinstance(filesystem, pafs.S3FileSystem)
        assert path == "lake/raw/a.csv"
        assert S3().path("s3a://lake/raw/a%20b.csv") == "lake/raw/a b.csv"
