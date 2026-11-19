from typing import ClassVar

import pyarrow.fs as pafs
import pytest

from quollara.sources.stores import S3, Gcs, Sftp, Store


@pytest.fixture
def serving(monkeypatch: pytest.MonkeyPatch) -> None:
    """Leaves the stores' registry as it was after the test."""
    monkeypatch.setattr(Store, "_serving", dict(Store._serving))


class TestStore:
    def test_serves_each_scheme_by_its_store(self) -> None:
        assert {
            scheme: type(Store.serving(scheme)) for scheme in ("s3", "S3A", "gs", "gcs")
        } == {"s3": S3, "S3A": S3, "gs": Gcs, "gcs": Gcs}
        assert isinstance(Store.serving("sftp"), Sftp)
        assert Store.serving("ftp") is None
        assert Store.known() == ("gcs://", "gs://", "s3://", "s3a://", "sftp://")

    @pytest.mark.usefixtures("serving")
    def test_a_new_store_serves_its_scheme_once_defined(self) -> None:
        class Archive(Store):
            schemes: ClassVar[tuple[str, ...]] = ("archive",)
            title: ClassVar[str] = "Archive"

            def reach(self, uri: str) -> tuple[pafs.FileSystem, str]:
                return pafs.LocalFileSystem(), self.path(uri)

        store = Store.serving("archive")

        assert isinstance(store, Archive)
        assert store.path("archive://box/2026/a.csv") == "box/2026/a.csv"
        assert "archive://" in Store.known()

    @pytest.mark.usefixtures("serving")
    def test_a_scheme_has_one_store(self) -> None:
        with pytest.raises(TypeError, match=r"s3:// is served by S3"):

            class Other(Store):
                schemes: ClassVar[tuple[str, ...]] = ("s3",)
                title: ClassVar[str] = "Other"

                def reach(self, uri: str) -> tuple[pafs.FileSystem, str]:
                    raise AssertionError

    def test_a_store_names_its_schemes(self) -> None:
        with pytest.raises(TypeError, match="must name its schemes and title"):

            class Nameless(Store):
                def reach(self, uri: str) -> tuple[pafs.FileSystem, str]:
                    raise AssertionError

    @pytest.mark.parametrize("uri", ["s3://bucket", "gs://bucket/", "s3:///a.csv"])
    def test_a_bucket_store_needs_a_bucket_and_a_path(self, uri: str) -> None:
        store = Store.serving(uri.split(":")[0])
        assert store is not None

        with pytest.raises(ValueError, match="needs a bucket and a path"):
            store.check(uri)
