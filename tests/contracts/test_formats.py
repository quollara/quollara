import hashlib
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.archives import archive_bytes
from support.ckan import FakeCkanPortal
from support.datasets import typed
from support.web import Response

from quollara.core.dataset import Snapshot, SnapshotDataset
from quollara.core.errors import ErrorType, SourceError
from quollara.core.format import Format
from quollara.core.result import FingerprintCovers, FingerprintKind
from quollara.formats import Csv, Parquet
from quollara.sources import Ckan, File

# Every test compares a CKAN resource with the same file read directly, so a
# change to either must run it: it is not marked ckan, and always runs.


def hosted_sources(
    directory: Path,
    portal: FakeCkanPortal,
    body: bytes,
    reader: Format,
    *,
    filename: str = "records.csv",
    member: str | None = None,
) -> list[SnapshotDataset]:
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


def assert_same_interpretation(
    snapshots: list[Snapshot], body: bytes, read: bytes | None = None
) -> None:
    """Checks both interpreted data and the options recorded as provenance.

    Args:
        snapshots: The same file, read by each source.
        body: The file's bytes, as delivered.
        read: The bytes the format reader parsed, such as an archive's
            member; the file's own when None.
    """
    first, *others = snapshots
    parsed = body if read is None else read
    for snapshot in snapshots:
        assert snapshot.info.fingerprint_kind is FingerprintKind.SHA256
        assert snapshot.info.fingerprint == hashlib.sha256(parsed).hexdigest()
        assert snapshot.info.fingerprint_covers is FingerprintCovers.FILE
        assert [f.sha256 for f in snapshot.info.files] in (
            [],
            [hashlib.sha256(body).hexdigest()],
        )
    for snapshot in others:
        assert snapshot.table.schema == first.table.schema
        assert snapshot.table.equals(first.table)
        assert snapshot.info.details == first.info.details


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


class TestFormatsAcrossSources:
    @pytest.mark.parametrize(
        ("body", "reader", "expected"),
        [
            pytest.param(
                b"code,qty\n001,2\n002,\n",
                Csv(schema={"qty": pa.int64()}),
                [{"code": "001", "qty": 2}, {"code": "002", "qty": None}],
                id="declared-types-and-empty-fields",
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
        self,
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

        assert typed(snapshots[0]).to_pylist() == expected
        assert_same_interpretation(snapshots, body)

    @pytest.mark.parametrize("explicit_member", [False, True])
    def test_archive_selection_is_shared_before_csv_interpretation(
        self,
        tmp_path: Path,
        ckan_portal: FakeCkanPortal,
        explicit_member: bool,
    ) -> None:
        payload = b"id,name\n001,caf\xe9\n"
        members = {"nested/records": payload}
        if explicit_member:
            members["readme.txt"] = b"Another member that must not be parsed."
        body = archive_bytes(members)
        reader = Csv(encoding="cp1252")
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

        assert snapshots[0].table.num_rows == 1
        assert snapshots[0].info.details["member"] == "nested/records"
        assert (
            snapshots[0].info.details["member_sha256"]
            == hashlib.sha256(payload).hexdigest()
        )
        assert_same_interpretation(snapshots, body, payload)

    def test_parquet_uses_the_same_format_contract_across_sources(
        self, tmp_path: Path, ckan_portal: FakeCkanPortal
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
            pytest.param(b"", Csv(), "no header row", id="strict-empty-file"),
            pytest.param(
                b"name\ncaf\xe9\n",
                Csv(),
                "column 'name' is not valid utf-8",
                id="strict-invalid-encoding",
            ),
        ],
    )
    def test_csv_failures_are_consistent_across_sources(
        self,
        tmp_path: Path,
        ckan_portal: FakeCkanPortal,
        body: bytes,
        reader: Csv,
        message: str,
    ) -> None:
        for source in hosted_sources(tmp_path, ckan_portal, body, reader):
            with pytest.raises(SourceError, match=message) as failure:
                source.snapshot()
            assert failure.value.error_type == ErrorType.INVALID_DATA

    @pytest.mark.parametrize("empty", [False, True], ids=["populated", "header-only"])
    def test_explicit_csv_interprets_datastore_dump_like_its_downloaded_copy(
        self, tmp_path: Path, datastore: FakeCkanPortal, empty: bool
    ) -> None:
        reader = Csv()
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

        assert remote.info.name == f"{datastore.url}/datastore/dump/records-1"
        assert_same_interpretation([remote, downloaded], body)
        assert not any("old-upload" in request for request in datastore.web.requests)
