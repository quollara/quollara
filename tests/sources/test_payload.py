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

from quollara.core.errors import ErrorType, SourceError
from quollara.core.format import ReadResult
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

        snapshot = File(
            path, format=Csv(encoding="cp1252"), member="nested/orders.csv"
        ).snapshot()

        assert snapshot.table.to_pylist() == [{"code": "001", "name": "café"}]
        assert snapshot.info.name == str(path)
        assert snapshot.info.fingerprint == hashlib.sha256(content).hexdigest()
        assert snapshot.info.files[0].sha256 == hashlib.sha256(body).hexdigest()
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

    def test_an_archive_without_files_fails(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"nested/": b""}))

        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        # What arrived holds nothing to read: a finding about the data.
        assert str(failure.value) == "ZIP archive has no file members"
        assert failure.value.error_type == ErrorType.INVALID_DATA
        assert failure.value.reason == "zip_member_missing"

    def test_an_ambiguous_archive_fails_without_selecting(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"a.csv": b"id\n1", "b.csv": b"id\n2"}))

        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        error = failure.value
        assert str(error) == "ZIP archive has 2 file members: 'a.csv', 'b.csv'"
        assert (error.error_type, error.reason, error.details, error.helps) == (
            ErrorType.INVALID_DATA,
            "zip_member_ambiguous",
            {"members": 2},
            "Select one with member=.",
        )

    def test_member_must_exist_and_be_unique(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"a.csv": b"id\n1"}))
        with pytest.raises(SourceError, match=r"no member 'missing\.csv'") as missing:
            File(path, member="missing.csv").snapshot()
        with zipfile.ZipFile(path, "a") as archive, warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            archive.writestr("a.csv", b"id\n2")
        with pytest.raises(SourceError, match="found 2 matches") as duplicated:
            File(path, member="a.csv").snapshot()

        # No member= can tell two members of one name apart.
        assert (missing.value.error_type, missing.value.reason) == (
            ErrorType.INVALID_DATA,
            "zip_member_missing",
        )
        assert (duplicated.value.error_type, duplicated.value.reason) == (
            ErrorType.INVALID_DATA,
            "zip_member_ambiguous",
        )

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
        with pytest.raises(SourceError) as failure:
            File(path, format="csv").snapshot()

        assert str(failure.value) == "the file is not a valid ZIP archive (BadZipFile)"
        assert failure.value.error_type == ErrorType.INVALID_DATA

    def test_zip_crc_failure_is_not_a_partial_snapshot(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.zip"
        # Stored bytes make a damaged payload deterministic without damaging metadata.
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("orders.csv", b"id\n12345\n")
        path.write_bytes(path.read_bytes().replace(b"12345", b"99999"))
        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        # zipfile's message names the member and its checksum.
        assert str(failure.value) == "ZIP member 'orders.csv' is corrupt (BadZipFile)"
        assert failure.value.error_type == ErrorType.INVALID_DATA
        assert failure.value.reason == "zip_member_corrupt"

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
        assert failure.value.error_type == ErrorType.INVALID_DATA
        assert failure.value.reason == "zip_member_incomplete"
        assert failure.value.details == {"expected_bytes": 8, "received_bytes": 5}

    @pytest.mark.parametrize(
        ("field", "value", "cause"),
        [(8, 0x1, "RuntimeError"), (10, 99, "NotImplementedError")],
        ids=["encrypted", "unknown-compression"],
    )
    def test_a_member_that_cannot_be_unpacked_is_not_supported(
        self, tmp_path: Path, field: int, value: int, cause: str
    ) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"orders.csv": b"id\n1\n"}))
        # The central directory marks the member encrypted, or names a
        # compression method zipfile does not have.
        data = bytearray(path.read_bytes())
        start = data.index(b"PK\x01\x02") + field
        data[start : start + 2] = value.to_bytes(2, "little")
        path.write_bytes(bytes(data))

        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        assert str(failure.value) == (
            "ZIP member 'orders.csv' is encrypted or compressed in a way that "
            f"cannot be read ({cause})"
        )
        assert failure.value.error_type == ErrorType.NOT_SUPPORTED

    def test_a_readers_own_error_is_not_an_archive_error(self, tmp_path: Path) -> None:
        class Failing:
            def read(self, path: Path) -> ReadResult:
                raise RuntimeError("the reader's own failure")

        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"orders.csv": b"id\n1\n"}))

        with pytest.raises(RuntimeError, match="the reader's own failure"):
            File(path, format=Failing()).snapshot()

    def test_a_member_whose_name_does_not_tell_its_format_fails(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.zip"
        path.write_bytes(archive_bytes({"orders.dat": b"id\n1\n"}))

        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        error = failure.value
        assert str(error) == "cannot tell the format of 'orders.dat' from its extension"
        assert (error.error_type, error.helps) == (
            ErrorType.INVALID_DEFINITION,
            "Pass format='csv' or format='parquet'.",
        )

    @pytest.mark.parametrize(
        "body",
        [
            pytest.param(archive_bytes({"orders.csv": b"id\n1\n"})[:40], id="cut"),
            pytest.param(b"", id="empty"),
            pytest.param(b"id\n1\n", id="plain"),
        ],
    )
    def test_a_member_of_a_file_that_is_not_a_valid_archive_is_invalid_data(
        self, tmp_path: Path, body: bytes
    ) -> None:
        # member= declares an archive, so bytes that are not one are the
        # data's problem, whatever the file's name.
        path = tmp_path / "orders_20261130.dat"
        path.write_bytes(body)
        with pytest.raises(SourceError) as failure:
            File(path, member="orders.csv").snapshot()

        assert str(failure.value) == "the file is not a valid ZIP archive (BadZipFile)"
        assert failure.value.error_type == ErrorType.INVALID_DATA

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
        with pytest.raises(SourceError) as failure:
            File(path, format="csv").snapshot()

        error = failure.value
        assert str(error) == "'orders.csv.gz' uses unsupported compression"
        assert (error.error_type, error.helps) == (
            ErrorType.NOT_SUPPORTED,
            "Decompress it first.",
        )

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

        snapshot = File(
            url, format=Csv(encoding="cp1252"), member="records.csv"
        ).snapshot()

        assert snapshot.table.to_pylist() == [{"name": "café"}]
        assert snapshot.info.name == url
        assert snapshot.info.fingerprint == hashlib.sha256(payload).hexdigest()
        assert snapshot.info.files[0].sha256 == hashlib.sha256(body).hexdigest()
        assert web_server.requests == ["/orders.zip"]

    def test_zip_malformed_csv_fails_without_a_partial_snapshot(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.zip"
        body = archive_bytes({"records.csv": b"id,name\n1,caf\xe9,extra\n"})
        path.write_bytes(body)

        with pytest.raises(SourceError, match="row 2 has 3"):
            File(path, format=Csv(encoding="cp1252")).snapshot()
