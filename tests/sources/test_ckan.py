import hashlib
import re
from datetime import UTC, datetime

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.ckan import FakeCkanPortal
from support.web import LocalWebServer, Response

from quollara.core.errors import SourceError
from quollara.sources import Ckan, CkanResource

CSV = b"Licence No.,Ward\nB02-4741962,5\nB02-4728645,\n"
FIELDS = [("Licence No.", "text"), ("Ward", "int4")]
ROWS = [("B02-4741962", 5), ("B02-4728645", None)]


@pytest.fixture
def portal(ckan_portal: FakeCkanPortal) -> Ckan:
    ckan_portal.add_table(
        "licences", "table-1", name="Licences data", fields=FIELDS, rows=ROWS
    )
    ckan_portal.add_file(
        "licences",
        "file-1",
        CSV,
        name="Licences data.csv",
        file_format="CSV",
        file_name="licences.csv",
        headers={"Last-Modified": "Sat, 17 Oct 2026 06:11:21 GMT"},
    )
    return Ckan(ckan_portal.url)


# Creating portals and resources


def test_creating_a_portal_or_a_resource_contacts_nothing() -> None:
    resource = Ckan("http://127.0.0.1:9/").resource("file-1")

    with pytest.raises(SourceError, match="could not reach the server"):
        resource.snapshot()


def test_a_portal_url_is_http_or_https() -> None:
    with pytest.raises(ValueError, match="starts with http:// or https://"):
        Ckan("ckan.example.org")


def test_csv_options_are_checked_when_a_resource_is_created(portal: Ckan) -> None:
    with pytest.raises(ValueError, match="single character"):
        portal.resource("file-1", delimiter=";;")


def test_a_resource_is_named_by_its_id_unless_named(portal: Ckan) -> None:
    assert portal.resource("file-1").name == "file-1"
    assert portal.resource("file-1", name="licences").name == "licences"


def test_an_empty_resource_id_is_rejected(portal: Ckan) -> None:
    with pytest.raises(ValueError, match="non-empty"):
        portal.resource("")


# Listing a dataset's resources


def test_resources_lists_names_formats_and_kinds(portal: Ckan) -> None:
    resources = portal.resources("licences")

    assert [(r.id, r.name, r.format, r.kind) for r in resources] == [
        ("table-1", "Licences data", "CSV", "table"),
        ("file-1", "Licences data.csv", "CSV", "file"),
    ]
    assert repr(resources[1]) == (
        "CkanResource(name='Licences data.csv', id='file-1', format='CSV', kind='file')"
    )


def test_a_resource_created_by_id_does_not_know_its_format_or_kind(
    portal: Ckan,
) -> None:
    resource = portal.resource("file-1")

    assert (resource.format, resource.kind) == (None, None)
    assert repr(resource) == "CkanResource(name='file-1', id='file-1')"


def test_listed_resources_are_ready_to_check(portal: Ckan) -> None:
    listed = portal.resources("licences")[1]

    assert isinstance(listed, CkanResource)
    assert listed.snapshot().table.num_rows == 2


def test_listing_an_unknown_dataset_fails(
    portal: Ckan, ckan_portal: FakeCkanPortal
) -> None:
    with pytest.raises(SourceError, match=f"^{ckan_portal.url} has no dataset 'nope'$"):
        portal.resources("nope")


def test_a_server_that_is_not_ckan_fails_clearly(web_server: LocalWebServer) -> None:
    web_server.serve("/api/3/action/package_show", Response(b"<html>hello</html>"))

    with pytest.raises(SourceError, match=r"not a CKAN API response; is .* a CKAN"):
        Ckan(web_server.url("")).resources("licences")


# File resources


def test_a_file_resource_is_read_like_a_file(portal: Ckan) -> None:
    resource = portal.resource("file-1", schema={"Ward": pa.int64()})

    table = resource.snapshot().table

    expected: dict[str, pa.DataType] = {"Licence No.": pa.string(), "Ward": pa.int64()}
    assert table.schema == pa.schema(expected)
    assert table.to_pylist() == [
        {"Licence No.": "B02-4741962", "Ward": 5},
        {"Licence No.": "B02-4728645", "Ward": None},
    ]


def test_a_file_snapshot_records_its_url_time_and_fingerprint(
    portal: Ckan, ckan_portal: FakeCkanPortal
) -> None:
    info = portal.resource("file-1").snapshot().info

    assert info.source == ckan_portal.resources["file-1"]["url"]
    assert info.modified_at == datetime(2026, 10, 17, 6, 11, 21, tzinfo=UTC)
    assert info.sha256 == hashlib.sha256(CSV).hexdigest()


def test_the_resource_format_wins_over_the_url(ckan_portal: FakeCkanPortal) -> None:
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table({"Ward": [5]}), sink)
    ckan_portal.add_file(
        "licences",
        "file-2",
        sink.getvalue().to_pybytes(),
        name="Licences",
        file_format="Parquet",
        file_name="download",
    )

    table = Ckan(ckan_portal.url).resource("file-2").snapshot().table

    assert table.to_pylist() == [{"Ward": 5}]


def test_without_a_resource_format_the_url_decides(ckan_portal: FakeCkanPortal) -> None:
    ckan_portal.add_file(
        "licences", "file-3", CSV, name="Licences", file_format="", file_name="a.csv"
    )

    assert Ckan(ckan_portal.url).resource("file-3").snapshot().table.num_rows == 2


@pytest.mark.parametrize(
    ("file_format", "file_name", "message"),
    [
        ("XLSX", "licences.xlsx", "unknown format 'xlsx'; expected 'csv' or 'parquet'"),
        ("CSV", "licences.csv.gz", "is compressed"),
        ("", "licences", "cannot tell the format of 'licences'"),
    ],
    ids=["unsupported", "compressed", "unknown"],
)
def test_file_resources_that_cannot_be_read_fail_naming_the_resource(
    ckan_portal: FakeCkanPortal, file_format: str, file_name: str, message: str
) -> None:
    ckan_portal.add_file(
        "licences",
        "file-9",
        CSV,
        name="Licences",
        file_format=file_format,
        file_name=file_name,
    )

    with pytest.raises(SourceError, match=f"resource 'file-9': .*{re.escape(message)}"):
        Ckan(ckan_portal.url).resource("file-9").snapshot()


def test_a_missing_resource_fails(portal: Ckan, ckan_portal: FakeCkanPortal) -> None:
    with pytest.raises(
        SourceError, match=f"^{ckan_portal.url} has no resource 'nope'$"
    ):
        portal.resource("nope").snapshot()


def test_each_snapshot_asks_the_portal_what_the_resource_is(
    portal: Ckan, ckan_portal: FakeCkanPortal
) -> None:
    resource = portal.resource("file-1")
    resource.snapshot()
    resource.snapshot()

    shows = [r for r in ckan_portal.web.requests if "resource_show" in r]
    assert len(shows) == 2
