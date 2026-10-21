"""A format interprets identical bytes identically, wherever they are hosted."""

import hashlib
import io
import zipfile
from pathlib import Path
from typing import Literal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.ckan import FakeCkanPortal
from support.web import Response

from quollara.core.dataset import Dataset, Snapshot
from quollara.core.errors import SourceError
from quollara.core.format import Format
from quollara.formats import Csv, Parquet
from quollara.sources import Ckan, File


def archive_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, body in members.items():
            archive.writestr(name, body)
    return buffer.getvalue()


def hosted_sources(
    directory: Path,
    portal: FakeCkanPortal,
    body: bytes,
    reader: Format,
    *,
    filename: str = "records.csv",
    member: str | None = None,
) -> list[Dataset]:
    """Hosts the same file locally, over HTTP, and as a CKAN file resource."""
    path = directory / filename
    path.write_bytes(body)
    url = portal.add_file(
        "records",
        "records-1",
        body,
        name="Records",
        # An explicit format must win even when portal metadata disagrees.
        file_format="Unknown publisher format",
        file_name=filename,
    )
    return [
        File(path, format=reader, member=member),
        File(url, format=reader, member=member),
        Ckan(portal.url).resource("records-1", format=reader, member=member),
    ]


def assert_same_interpretation(snapshots: list[Snapshot], body: bytes) -> None:
    """Checks both interpreted data and the options recorded as provenance."""
    first, *others = snapshots
    for snapshot in snapshots:
        assert snapshot.info.sha256 == hashlib.sha256(body).hexdigest()
    for snapshot in others:
        assert snapshot.table.schema == first.table.schema
        assert snapshot.table.equals(first.table)
        assert snapshot.info.details == first.info.details


@pytest.mark.parametrize(
    ("body", "reader", "expected"),
    [
        pytest.param(
            b"code,qty\n001,2\n002,NA\n",
            Csv(schema={"qty": pa.int64()}, null_values=("NA",)),
            [{"code": "001", "qty": 2}, {"code": "002", "qty": None}],
            id="declared-types-and-nulls",
        ),
        pytest.param(
            b"num\xe9ro;name\n001;caf\xe9\n",
            Csv(encoding="cp1252", delimiter=";"),
            [{"numéro": "001", "name": "café"}],
            id="encoding-and-delimiter",
        ),
        pytest.param(
            b'id,note\r\n001,"first\r\nsecond, quoted"\r\n',
            Csv(),
            [{"id": "001", "note": "first\r\nsecond, quoted"}],
            id="quoted-multiline",
        ),
        pytest.param(
            b"code,qty\n",
            Csv(),
            [],
            id="header-only",
        ),
    ],
)
def test_business_csv_has_the_same_meaning_across_sources(
    tmp_path: Path,
    ckan_portal: FakeCkanPortal,
    body: bytes,
    reader: Csv,
    expected: list[dict[str, object]],
) -> None:
    snapshots = [
        source.snapshot()
        for source in hosted_sources(tmp_path, ckan_portal, body, reader)
    ]

    assert snapshots[0].table.to_pylist() == expected
    assert_same_interpretation(snapshots, body)


@pytest.mark.parametrize(
    ("body", "encoding", "expected_cells", "expected_statuses"),
    [
        pytest.param(
            b"id,note\n1,extra,field\n2\n\n",
            "utf-8",
            [["id", "note"], ["1", "extra", "field"], ["2"], []],
            [
                "ok",
                "field_count_mismatch",
                "field_count_mismatch",
                "field_count_mismatch",
            ],
            id="wrong-width-and-blank-records",
        ),
        pytest.param(
            b'id,note\r\n1,"first\r\nsecond, caf\xe9"\r\n',
            "cp1252",
            [["id", "note"], ["1", "first\r\nsecond, café"]],
            ["ok", "ok"],
            id="quoted-multiline-and-encoding",
        ),
        pytest.param(b"", "utf-8", [], [], id="empty"),
        pytest.param(
            b"id,note\n",
            "utf-8",
            [["id", "note"]],
            ["ok"],
            id="header-only",
        ),
    ],
)
def test_diagnostic_csv_has_the_same_meaning_across_sources(
    tmp_path: Path,
    ckan_portal: FakeCkanPortal,
    body: bytes,
    encoding: str,
    expected_cells: list[list[str]],
    expected_statuses: list[str],
) -> None:
    reader = Csv(mode="records", encoding=encoding)
    snapshots = [
        source.snapshot()
        for source in hosted_sources(tmp_path, ckan_portal, body, reader)
    ]
    table = snapshots[0].table

    assert table["cells"].to_pylist() == expected_cells
    assert table["parse_status"].to_pylist() == expected_statuses
    assert "".join(row["raw_text"] for row in table.to_pylist()) == body.decode(
        encoding
    )
    assert_same_interpretation(snapshots, body)


@pytest.mark.parametrize("explicit_member", [False, True])
@pytest.mark.parametrize("mode", ["table", "records"])
def test_archive_selection_is_shared_before_csv_interpretation(
    tmp_path: Path,
    ckan_portal: FakeCkanPortal,
    explicit_member: bool,
    mode: Literal["table", "records"],
) -> None:
    payload = b"id,name\n001,caf\xe9\n"
    members = {"nested/records": payload}
    if explicit_member:
        members["readme.txt"] = b"Another member that must not be parsed."
    body = archive_bytes(members)
    reader = Csv(mode=mode, encoding="cp1252")
    snapshots = [
        source.snapshot()
        for source in hosted_sources(
            tmp_path,
            ckan_portal,
            body,
            reader,
            filename="records.zip",
            member="nested/records" if explicit_member else None,
        )
    ]

    assert snapshots[0].table.num_rows == (2 if mode == "records" else 1)
    assert snapshots[0].info.details["member"] == "nested/records"
    assert (
        snapshots[0].info.details["member_sha256"]
        == hashlib.sha256(payload).hexdigest()
    )
    assert_same_interpretation(snapshots, body)


def test_parquet_uses_the_same_format_contract_across_sources(
    tmp_path: Path, ckan_portal: FakeCkanPortal
) -> None:
    expected = pa.table({"code": ["001", "002"], "qty": [2, None]})
    buffer = pa.BufferOutputStream()
    pq.write_table(expected, buffer)
    body = buffer.getvalue().to_pybytes()
    snapshots = [
        source.snapshot()
        for source in hosted_sources(
            tmp_path, ckan_portal, body, Parquet(), filename="download"
        )
    ]

    assert snapshots[0].table.equals(expected)
    assert_same_interpretation(snapshots, body)


@pytest.mark.parametrize(
    ("body", "reader", "message"),
    [
        pytest.param(b"id\n1,extra\n", Csv(), "CSV", id="strict-wrong-width"),
        pytest.param(b"", Csv(), "CSV", id="strict-empty-file"),
        pytest.param(b"name\ncaf\xe9\n", Csv(), "CSV", id="strict-invalid-encoding"),
        pytest.param(
            b"name\ncaf\xe9\n",
            Csv(mode="records"),
            "no partial snapshot",
            id="diagnostic-invalid-encoding",
        ),
        pytest.param(
            b'id\n"unterminated\n',
            Csv(mode="records"),
            "no partial snapshot",
            id="diagnostic-unrecoverable-quoting",
        ),
    ],
)
def test_csv_failures_are_consistent_across_sources(
    tmp_path: Path,
    ckan_portal: FakeCkanPortal,
    body: bytes,
    reader: Csv,
    message: str,
) -> None:
    for source in hosted_sources(tmp_path, ckan_portal, body, reader):
        with pytest.raises(SourceError, match=message):
            source.snapshot()


@pytest.fixture
def datastore(ckan_portal: FakeCkanPortal) -> FakeCkanPortal:
    ckan_portal.add_table(
        "records",
        "records-1",
        name="Records",
        fields=[("qty", "int4")],
        rows=[(7,), (None,)],
    )
    return ckan_portal


@pytest.mark.parametrize(
    "reader", [Csv(), Csv(mode="records")], ids=["table", "records"]
)
@pytest.mark.parametrize("empty", [False, True], ids=["populated", "header-only"])
def test_explicit_csv_interprets_datastore_dump_like_its_downloaded_copy(
    tmp_path: Path, datastore: FakeCkanPortal, reader: Csv, empty: bool
) -> None:
    body = b"_id,qty\r\n"
    if empty:
        datastore.tables["records-1"].rows.clear()
    else:
        body += b"1,7\r\n2,\r\n"
    datastore.web.serve("/datastore/dump/records-1", Response(body))
    path = tmp_path / "downloaded-dump.csv"
    path.write_bytes(body)

    remote = Ckan(datastore.url).resource("records-1", format=reader).snapshot()
    downloaded = File(path, format=reader).snapshot()

    assert remote.info.source == f"{datastore.url}/datastore/dump/records-1"
    assert_same_interpretation([remote, downloaded], body)
    assert not any("old-upload" in request for request in datastore.web.requests)
