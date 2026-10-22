import hashlib
import warnings
import zipfile
from pathlib import Path
from typing import Literal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.archives import BUNDLE, GZIPPED_CSV, Bundle, GzipCsv, archive_bytes
from support.web import LocalWebServer, Response

from quollara.core.errors import SourceError
from quollara.formats import Csv
from quollara.sources import File


class TestReadFile:
    def test_zip_member_selection_preserves_archive_and_payload_provenance(
        self,
        tmp_path: Path,
    ) -> None:
        content = "code,name\n001,café\n".encode("cp1252")
        body = archive_bytes({"notes.txt": b"read me", "nested/orders.csv": content})
        path = tmp_path / "orders.zip"
        path.write_bytes(body)

        snapshot = File(path, member="nested/orders.csv", encoding="cp1252").snapshot()

        assert snapshot.table.to_pylist() == [{"code": "001", "name": "café"}]
        assert snapshot.info.source == str(path)
        assert snapshot.info.sha256 == hashlib.sha256(body).hexdigest()
        assert snapshot.info.details == {
            "member": "nested/orders.csv",
            "member_sha256": hashlib.sha256(content).hexdigest(),
            "format": "csv",
            "encoding": "cp1252",
            "delimiter": ",",
        }

    def test_single_member_is_selected_but_directories_are_ignored(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.ZIP"
        path.write_bytes(
            archive_bytes({"nested/": b"", "nested/orders.csv": b"id\n1\n"})
        )

        assert File(path).snapshot().table.to_pylist() == [{"id": "1"}]

    @pytest.mark.parametrize("members", [{}, {"a.csv": b"id\n1", "b.csv": b"id\n2"}])
    def test_empty_or_ambiguous_archive_fails_without_selecting(
        self, tmp_path: Path, members: dict[str, bytes]
    ) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes(members))

        with pytest.raises(SourceError, match="select one with member="):
            File(path).snapshot()

    def test_member_must_exist_and_be_unique(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"a.csv": b"id\n1"}))
        with pytest.raises(SourceError, match="found 0 matches"):
            File(path, member="missing.csv").snapshot()
        with zipfile.ZipFile(path, "a") as archive, warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            archive.writestr("a.csv", b"id\n2")
        with pytest.raises(SourceError, match="found 2 matches"):
            File(path, member="a.csv").snapshot()

    def test_member_names_are_labels_not_extraction_paths(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"../escape.csv": b"id\n1"}))

        assert File(path, member="../escape.csv").snapshot().table.to_pylist() == [
            {"id": "1"}
        ]
        assert not (tmp_path.parent / "escape.csv").exists()

    def test_archive_member_can_have_an_explicit_format(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"records": b"id\n1\n"}))

        assert File(path, member="records", format="csv").snapshot().table.num_rows == 1

    def test_zip_can_contain_parquet(self, tmp_path: Path) -> None:
        sink = pa.BufferOutputStream()
        pq.write_table(pa.table({"id": [1, 2]}), sink)
        path = tmp_path / "orders.zip"
        path.write_bytes(
            archive_bytes({"records.parquet": sink.getvalue().to_pybytes()})
        )

        assert File(path).snapshot().table.to_pylist() == [{"id": 1}, {"id": 2}]

    @pytest.mark.parametrize("body", [b"not zip", b"PK\x03\x04truncated"])
    def test_corrupt_archive_does_not_fall_through_to_csv(
        self, tmp_path: Path, body: bytes
    ) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(body)
        with pytest.raises(SourceError, match="ZIP archive"):
            File(path, format="csv").snapshot()

    def test_zip_crc_failure_is_not_a_partial_snapshot(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.zip"
        # Stored bytes make a damaged payload deterministic without damaging metadata.
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("orders.csv", b"id\n12345\n")
        path.write_bytes(path.read_bytes().replace(b"12345", b"99999"))
        with pytest.raises(SourceError, match="CRC"):
            File(path).snapshot()

    def test_a_member_shorter_than_the_archive_lists_fails(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("orders.csv", b"id\n1\n")
        # The central directory lists the member as 3 bytes longer than stored.
        data = bytearray(path.read_bytes())
        size_field = data.index(b"PK\x01\x02") + 24
        listed = int.from_bytes(data[size_field : size_field + 4], "little")
        data[size_field : size_field + 4] = (listed + 3).to_bytes(4, "little")
        path.write_bytes(bytes(data))

        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        assert str(failure.value) == (
            "ZIP member 'orders.csv' is incomplete: 8 bytes expected, 5 received"
        )

    def test_a_member_whose_name_does_not_tell_its_format_fails(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"orders.dat": b"id\n1\n"}))

        with pytest.raises(
            SourceError, match=r"cannot tell the format of 'orders\.dat'"
        ):
            File(path).snapshot()

    def test_a_member_option_for_plain_file_fails(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.csv"
        path.write_text("id\n1\n")
        with pytest.raises(SourceError, match="not a ZIP archive"):
            File(path, member="orders.csv").snapshot()

    def test_a_custom_reader_gets_a_zip_container_as_is(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.bundle"
        path.write_bytes(BUNDLE)

        snapshot = File(path, format=Bundle()).snapshot()

        assert snapshot.table.to_pylist() == [{"id": 1}, {"id": 2}]
        assert snapshot.info.details == {"format": "bundle"}

    @pytest.mark.parametrize("name", ["orders.zip", "orders.download"])
    def test_a_custom_reader_reads_the_member_an_archive_holds(
        self, tmp_path: Path, name: str
    ) -> None:
        # A .zip name, or member=, means the bundle is inside an archive.
        path = tmp_path / name
        path.write_bytes(archive_bytes({"orders.bundle": BUNDLE}))
        member = None if name.endswith(".zip") else "orders.bundle"

        snapshot = File(path, format=Bundle(), member=member).snapshot()

        assert snapshot.table.to_pylist() == [{"id": 1}, {"id": 2}]
        assert snapshot.info.details["member"] == "orders.bundle"

    def test_only_a_custom_reader_reads_a_compressed_member(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"orders.csv.gz": GZIPPED_CSV}))

        snapshot = File(path, format=GzipCsv()).snapshot()

        assert snapshot.table.to_pylist() == [{"id": 1}, {"id": 2}]
        assert snapshot.info.details["member"] == "orders.csv.gz"
        with pytest.raises(SourceError, match="unsupported compression"):
            File(path, format="csv").snapshot()

    @pytest.mark.parametrize("reader", ["csv", Csv()], ids=["named", "object"])
    def test_quollaras_readers_open_zip_bytes_under_another_name(
        self, tmp_path: Path, reader: Literal["csv"] | Csv
    ) -> None:
        path = tmp_path / "orders.download"
        path.write_bytes(archive_bytes({"orders.csv": b"id\n1\n"}))

        snapshot = File(path, format=reader).snapshot()

        assert snapshot.table.to_pylist() == [{"id": "1"}]
        assert snapshot.info.details["member"] == "orders.csv"

    def test_empty_archive_member_is_rejected_before_io(self) -> None:
        with pytest.raises(ValueError, match="member must be a non-empty"):
            File("absent.zip", member="")
        with pytest.raises(ValueError, match="member must be a non-empty"):
            File("absent.zip", format=Csv(), member="")

    def test_url_zip_uses_the_same_selection_and_decoding(
        self,
        web_server: LocalWebServer,
    ) -> None:
        payload = b"name\ncaf\xe9\n"
        body = archive_bytes({"records.csv": payload, "readme.txt": b"read me"})
        url = web_server.serve("/orders.zip", Response(body))

        snapshot = File(url, member="records.csv", encoding="cp1252").snapshot()

        assert snapshot.table.to_pylist() == [{"name": "café"}]
        assert snapshot.info.source == url
        assert snapshot.info.sha256 == hashlib.sha256(body).hexdigest()
        assert web_server.requests == ["/orders.zip"]

    def test_zip_malformed_csv_fails_without_a_partial_snapshot(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.zip"
        body = archive_bytes({"records.csv": b"id,name\n1,caf\xe9,extra\n"})
        path.write_bytes(body)

        with pytest.raises(SourceError, match="Expected 2 columns, got 3"):
            File(path, format=Csv(encoding="cp1252")).snapshot()
