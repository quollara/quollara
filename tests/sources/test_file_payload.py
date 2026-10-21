import hashlib
import io
import warnings
import zipfile
from pathlib import Path
from typing import Literal

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import pytest
from support.ckan import FakeCkanPortal
from support.web import LocalWebServer, Response

from quollara.core.errors import SourceError
from quollara.core.format import ReadResult
from quollara.formats import Csv
from quollara.sources import Ckan, File


def archive_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_zip_member_selection_preserves_archive_and_payload_provenance(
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


def test_single_member_is_selected_but_directories_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "orders.ZIP"
    path.write_bytes(archive_bytes({"nested/": b"", "nested/orders.csv": b"id\n1\n"}))

    assert File(path).snapshot().table.to_pylist() == [{"id": "1"}]


@pytest.mark.parametrize("members", [{}, {"a.csv": b"id\n1", "b.csv": b"id\n2"}])
def test_empty_or_ambiguous_archive_fails_without_selecting(
    tmp_path: Path, members: dict[str, bytes]
) -> None:
    path = tmp_path / "orders.zip"
    path.write_bytes(archive_bytes(members))

    with pytest.raises(SourceError, match="select one with member="):
        File(path).snapshot()


def test_member_must_exist_and_be_unique(tmp_path: Path) -> None:
    path = tmp_path / "orders.zip"
    path.write_bytes(archive_bytes({"a.csv": b"id\n1"}))
    with pytest.raises(SourceError, match="found 0 matches"):
        File(path, member="missing.csv").snapshot()
    with zipfile.ZipFile(path, "a") as archive, warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        archive.writestr("a.csv", b"id\n2")
    with pytest.raises(SourceError, match="found 2 matches"):
        File(path, member="a.csv").snapshot()


def test_member_names_are_labels_not_extraction_paths(tmp_path: Path) -> None:
    path = tmp_path / "orders.zip"
    path.write_bytes(archive_bytes({"../escape.csv": b"id\n1"}))

    assert File(path, member="../escape.csv").snapshot().table.to_pylist() == [
        {"id": "1"}
    ]
    assert not (tmp_path.parent / "escape.csv").exists()


def test_archive_member_can_have_an_explicit_format(tmp_path: Path) -> None:
    path = tmp_path / "orders.zip"
    path.write_bytes(archive_bytes({"records": b"id\n1\n"}))

    assert File(path, member="records", format="csv").snapshot().table.num_rows == 1


def test_zip_can_contain_parquet(tmp_path: Path) -> None:
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table({"id": [1, 2]}), sink)
    path = tmp_path / "orders.zip"
    path.write_bytes(archive_bytes({"records.parquet": sink.getvalue().to_pybytes()}))

    assert File(path).snapshot().table.to_pylist() == [{"id": 1}, {"id": 2}]


@pytest.mark.parametrize("body", [b"not zip", b"PK\x03\x04truncated"])
def test_corrupt_archive_does_not_fall_through_to_csv(
    tmp_path: Path, body: bytes
) -> None:
    path = tmp_path / "orders.zip"
    path.write_bytes(body)
    with pytest.raises(SourceError, match="ZIP archive"):
        File(path, format="csv").snapshot()


def test_zip_crc_failure_is_not_a_partial_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "orders.zip"
    # Stored bytes make a damaged payload deterministic without damaging metadata.
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("orders.csv", b"id\n12345\n")
    path.write_bytes(path.read_bytes().replace(b"12345", b"99999"))
    with pytest.raises(SourceError, match="CRC"):
        File(path).snapshot()


def test_a_member_option_for_plain_file_fails(tmp_path: Path) -> None:
    path = tmp_path / "orders.csv"
    path.write_text("id\n1\n")
    with pytest.raises(SourceError, match="not a ZIP archive"):
        File(path, member="orders.csv").snapshot()


class Bundle:
    """A format whose files are ZIP containers, as workbooks are.

    A bundle holds its rows in ``rows.csv``, beside other parts.
    """

    def read(self, path: Path) -> ReadResult:
        with zipfile.ZipFile(path) as bundle:
            rows = pacsv.read_csv(io.BytesIO(bundle.read("rows.csv")))
        return ReadResult(rows, {"format": "bundle"})


BUNDLE = archive_bytes({"rows.csv": b"id\n1\n2\n", "styles.xml": b"<styles/>"})


def test_a_custom_reader_gets_a_zip_container_as_is(tmp_path: Path) -> None:
    path = tmp_path / "orders.bundle"
    path.write_bytes(BUNDLE)

    snapshot = File(path, format=Bundle()).snapshot()

    assert snapshot.table.to_pylist() == [{"id": 1}, {"id": 2}]
    assert snapshot.info.details == {"format": "bundle"}


def test_a_custom_reader_gets_a_ckan_zip_container_as_is(
    ckan_portal: FakeCkanPortal,
) -> None:
    ckan_portal.add_file(
        "orders",
        "orders-1",
        BUNDLE,
        name="Orders",
        file_format="BUNDLE",
        file_name="orders.bundle",
    )

    resource = Ckan(ckan_portal.url).resource("orders-1", format=Bundle())

    assert resource.snapshot().table.to_pylist() == [{"id": 1}, {"id": 2}]


@pytest.mark.parametrize("name", ["orders.zip", "orders.download"])
def test_a_custom_reader_reads_the_member_an_archive_holds(
    tmp_path: Path, name: str
) -> None:
    # A .zip name, or member=, means the bundle is inside an archive.
    path = tmp_path / name
    path.write_bytes(archive_bytes({"orders.bundle": BUNDLE}))
    member = None if name.endswith(".zip") else "orders.bundle"

    snapshot = File(path, format=Bundle(), member=member).snapshot()

    assert snapshot.table.to_pylist() == [{"id": 1}, {"id": 2}]
    assert snapshot.info.details["member"] == "orders.bundle"


@pytest.mark.parametrize("reader", ["csv", Csv()], ids=["named", "object"])
def test_quollaras_readers_open_zip_bytes_under_another_name(
    tmp_path: Path, reader: Literal["csv"] | Csv
) -> None:
    path = tmp_path / "orders.download"
    path.write_bytes(archive_bytes({"orders.csv": b"id\n1\n"}))

    snapshot = File(path, format=reader).snapshot()

    assert snapshot.table.to_pylist() == [{"id": "1"}]
    assert snapshot.info.details["member"] == "orders.csv"


@pytest.mark.parametrize("encoding", ["cp1252", "utf-16", "utf-8"])
def test_explicit_csv_encoding_applies_to_headers_and_values(
    tmp_path: Path, encoding: str
) -> None:
    path = tmp_path / "orders.csv"
    path.write_bytes("numéro;name;qty\n001;café;2\n".encode(encoding))

    snapshot = File(
        path, encoding=encoding, delimiter=";", schema={"qty": pa.int64()}
    ).snapshot()

    assert snapshot.table.to_pylist() == [{"numéro": "001", "name": "café", "qty": 2}]
    assert snapshot.info.details["encoding"] == encoding


@pytest.mark.parametrize("body", [b"name\ncaf\xe9\n", b"nam\xffe\n1\n"])
def test_utf8_does_not_replace_invalid_bytes(tmp_path: Path, body: bytes) -> None:
    path = tmp_path / "orders.csv"
    path.write_bytes(body)
    with pytest.raises(SourceError):
        File(path).snapshot()


@pytest.mark.parametrize("encoding", ["not-an-encoding", "base64_codec", "rot_13"])
def test_encoding_is_validated_before_io(encoding: str) -> None:
    with pytest.raises(ValueError, match="not a text encoding"):
        File("absent.csv", encoding=encoding)


def test_encoding_cannot_be_supplied_for_parquet() -> None:
    with pytest.raises(ValueError, match="apply to CSV files only"):
        File("absent.parquet", encoding="cp1252")


def test_explicit_encoding_never_replaces_undecodable_bytes(tmp_path: Path) -> None:
    path = tmp_path / "orders.csv"
    path.write_bytes(b"id\n\x81\n")

    with pytest.raises(SourceError):
        File(path, encoding="cp1252").snapshot()


def test_empty_archive_member_is_rejected_before_io() -> None:
    with pytest.raises(ValueError, match="member must be a non-empty"):
        File("absent.zip", member="")
    with pytest.raises(ValueError, match="member must be a non-empty"):
        File("absent.zip", format=Csv(), member="")


def test_url_zip_uses_the_same_selection_and_decoding(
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


@pytest.mark.parametrize("metadata_format", ["ZIP", "CSV", ""])
def test_ckan_file_zip_uses_shared_selection_and_decoding(
    ckan_portal: FakeCkanPortal, metadata_format: str
) -> None:
    payload = b"name\ncaf\xe9\n"
    body = archive_bytes({"records.csv": payload, "readme.txt": b"read me"})
    url = ckan_portal.add_file(
        "orders",
        "orders-1",
        body,
        name="Orders",
        file_format=metadata_format,
        file_name="orders.zip",
    )

    snapshot = (
        Ckan(ckan_portal.url)
        .resource("orders-1", member="records.csv", encoding="cp1252")
        .snapshot()
    )

    assert snapshot.table.to_pylist() == [{"name": "café"}]
    assert snapshot.info.source == url
    assert snapshot.info.sha256 == hashlib.sha256(body).hexdigest()
    assert snapshot.info.details["member_sha256"] == hashlib.sha256(payload).hexdigest()


def test_ckan_zip_metadata_without_url_extension(ckan_portal: FakeCkanPortal) -> None:
    ckan_portal.add_file(
        "orders",
        "orders-1",
        archive_bytes({"records.csv": b"id\n1\n"}),
        name="Orders",
        file_format="ZIP",
        file_name="download",
    )

    assert Ckan(ckan_portal.url).resource("orders-1").snapshot().table.num_rows == 1


def test_ckan_explicit_format_for_extensionless_member(
    ckan_portal: FakeCkanPortal,
) -> None:
    ckan_portal.add_file(
        "orders",
        "orders-1",
        archive_bytes({"records": b"id\n1\n"}),
        name="Orders",
        file_format="ZIP",
        file_name="orders.zip",
    )

    assert (
        Ckan(ckan_portal.url)
        .resource("orders-1", member="records", format="csv")
        .snapshot()
        .table.num_rows
        == 1
    )


@pytest.mark.parametrize(
    ("member", "encoding", "message"),
    [
        ("records.csv", "utf-8", "file resources only"),
        (None, "cp1252", "requires UTF-8 and comma"),
    ],
)
def test_ckan_table_rejects_file_only_interpretation_options(
    ckan_portal: FakeCkanPortal,
    member: str | None,
    encoding: str,
    message: str,
) -> None:
    ckan_portal.add_table(
        "orders", "orders-1", name="Orders", fields=[("id", "text")], rows=[["1"]]
    )
    resource = Ckan(ckan_portal.url).resource(
        "orders-1", member=member, encoding=encoding
    )

    with pytest.raises(SourceError, match=message):
        resource.snapshot()


def test_ckan_table_rejects_file_format_override(ckan_portal: FakeCkanPortal) -> None:
    ckan_portal.add_table(
        "orders", "orders-1", name="Orders", fields=[("id", "text")], rows=[["1"]]
    )

    with pytest.raises(SourceError, match="datastore dump is CSV"):
        Ckan(ckan_portal.url).resource("orders-1", format="parquet").snapshot()


def test_zip_malformed_csv_fails_without_a_partial_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "orders.zip"
    body = archive_bytes({"records.csv": b"id,name\n1,caf\xe9,extra\n"})
    path.write_bytes(body)

    with pytest.raises(SourceError, match="Expected 2 columns, got 3"):
        File(path, format=Csv(encoding="cp1252")).snapshot()
