import pyarrow.fs as pafs
import pytest

from quollara.sources import File
from quollara.sources.stores import Gcs

pytestmark = pytest.mark.gcs


class TestGcs:
    @pytest.mark.parametrize("scheme", ["gs", "gcs"])
    def test_reaches_the_bucket_and_key(self, scheme: str) -> None:
        filesystem, path = Gcs().reach(f"{scheme}://lake/raw/a.csv")

        assert isinstance(filesystem, pafs.GcsFileSystem)
        assert path == "lake/raw/a.csv"

    def test_a_file_in_gcs_connects_to_nothing_until_read(self) -> None:
        dataset = File("gcs://no-such-bucket/prices.csv")

        assert dataset.name == "prices.csv"
        assert dataset.delivery_kind == "file"
