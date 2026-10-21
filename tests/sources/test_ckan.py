import hashlib
import json
import re
import urllib.request
from datetime import UTC, date, datetime, time
from decimal import Decimal
from functools import partial
from urllib.parse import urlsplit

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.ckan import FakeCkanPortal
from support.web import LocalWebServer, Response

from quollara.core.errors import SourceError
from quollara.formats import Csv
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
    with pytest.raises(SourceError) as failure:
        portal.resources("nope")

    assert str(failure.value) == (
        f"{ckan_portal.url}/api/3/action/package_show: HTTP 404 "
        "while requesting dataset 'nope': Not found: Dataset was not found.; "
        "check the requested ID and API endpoint"
    )


@pytest.mark.parametrize("subject", ["dataset", "resource"])
@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (401, "Unauthorized"),
        (403, "Forbidden"),
        (404, "Not Found"),
        (500, "Internal Server Error"),
    ],
)
def test_http_errors_without_ckan_json_name_the_status_subject_and_endpoint(
    web_server: LocalWebServer, subject: str, status: int, reason: str
) -> None:
    action = "package_show" if subject == "dataset" else "resource_show"
    endpoint = web_server.serve(
        f"/api/3/action/{action}",
        Response(b"<html>request failed</html>", status=status),
    )
    portal = Ckan(web_server.url(""))
    read = (
        partial(portal.resources, "nope")
        if subject == "dataset"
        else portal.resource("nope").snapshot
    )

    with pytest.raises(SourceError) as failure:
        read()

    expected = f"{endpoint}: HTTP {status} while requesting {subject} 'nope': {reason}"
    if status == 404:
        expected += "; check the requested ID and API endpoint"
    assert str(failure.value) == expected


@pytest.mark.parametrize("status", [200, 400, 403, 500])
@pytest.mark.parametrize(
    "error", ["Permission denied", {"message": "Permission denied", "__type": "Denied"}]
)
def test_ckan_error_details_are_preserved(
    web_server: LocalWebServer, status: int, error: object
) -> None:
    endpoint = web_server.serve(
        "/api/3/action/package_show",
        Response(
            json.dumps({"success": False, "error": error}).encode(), status=status
        ),
    )

    with pytest.raises(SourceError) as failure:
        Ckan(web_server.url("")).resources("licences")

    assert str(failure.value) == (
        f"{endpoint}: HTTP {status} while requesting dataset 'licences': "
        "Permission denied"
    )


def test_http_failure_cannot_be_overridden_by_a_success_envelope(
    web_server: LocalWebServer,
) -> None:
    web_server.serve(
        "/api/3/action/package_show",
        Response(b'{"success": true, "result": {"resources": []}}', status=500),
    )

    with pytest.raises(SourceError, match=r"HTTP 500.*Internal Server Error"):
        Ckan(web_server.url("")).resources("licences")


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
        ("CSV", "licences.csv.gz", "unsupported compression"),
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
    with pytest.raises(SourceError) as failure:
        portal.resource("nope").snapshot()

    assert str(failure.value) == (
        f"{ckan_portal.url}/api/3/action/resource_show: HTTP 404 "
        "while requesting resource 'nope': Not found: Resource was not found.; "
        "check the requested ID and API endpoint"
    )


def test_each_snapshot_asks_the_portal_what_the_resource_is(
    portal: Ckan, ckan_portal: FakeCkanPortal
) -> None:
    resource = portal.resource("file-1")
    resource.snapshot()
    resource.snapshot()

    shows = [r for r in ckan_portal.web.requests if "resource_show" in r]
    assert len(shows) == 2


# Datastore tables


def test_a_table_is_read_from_its_dump_with_the_declared_types(portal: Ckan) -> None:
    table = portal.resource("table-1").snapshot().table

    expected: dict[str, pa.DataType] = {"Licence No.": pa.string(), "Ward": pa.int64()}
    assert table.schema == pa.schema(expected)
    assert table.to_pylist() == [
        {"Licence No.": "B02-4741962", "Ward": 5},
        {"Licence No.": "B02-4728645", "Ward": None},
    ]


def test_a_table_is_never_read_from_its_own_url(
    portal: Ckan, ckan_portal: FakeCkanPortal
) -> None:
    stale = urlsplit(ckan_portal.resources["table-1"]["url"]).path

    portal.resource("table-1").snapshot()

    assert "/datastore/dump/table-1" in ckan_portal.web.requests
    assert stale not in ckan_portal.web.requests


def test_every_ckan_type_maps_to_an_arrow_type(ckan_portal: FakeCkanPortal) -> None:
    columns = [
        ("whole", "int8", 7, pa.int64()),
        ("decimal", "numeric", 12.5, pa.float64()),
        ("ratio", "float8", 0.25, pa.float64()),
        ("flag", "bool", True, pa.bool_()),
        ("day", "date", date(2026, 10, 17), pa.date32()),
        ("moment", "timestamp", datetime(2026, 10, 17, 6, 11), pa.timestamp("us")),
        (
            "instant",
            "timestamptz",
            datetime(2026, 10, 17, 6, 11, tzinfo=UTC),
            pa.timestamp("us", tz="UTC"),
        ),
        ("clock", "time", time(14, 30), pa.time64("us")),
        ("code", "text", "01234", pa.string()),
        ("tags", "_text", "{a,b}", pa.string()),
        ("shape", "geometry", "POINT(1 2)", pa.string()),
    ]
    ckan_portal.add_table(
        "types",
        "table-2",
        name="Types",
        fields=[(name, ckan_type) for name, ckan_type, _, _ in columns],
        rows=[tuple(value for _, _, value, _ in columns)],
    )

    table = Ckan(ckan_portal.url).resource("table-2").snapshot().table

    assert [(f.name, f.type) for f in table.schema] == [
        (name, arrow_type) for name, _, _, arrow_type in columns
    ]
    assert table.to_pylist() == [{name: value for name, _, value, _ in columns}]


def test_declared_types_can_be_replaced(portal: Ckan) -> None:
    resource = portal.resource("table-1", schema={"Ward": pa.string()})

    assert resource.snapshot().table.column("Ward").to_pylist() == ["5", None]


def numeric_table(ckan_portal: FakeCkanPortal, *values: str | None) -> Ckan:
    """A table whose one column the portal declares numeric, written as given."""
    ckan_portal.add_table(
        "amounts",
        "table-2",
        name="Amounts",
        fields=[("amount", "numeric")],
        rows=[(value,) for value in values],
    )
    return Ckan(ckan_portal.url)


def test_numeric_values_that_float64_holds_exactly_are_read_as_float64(
    ckan_portal: FakeCkanPortal,
) -> None:
    # 15 digits or fewer always read back; longer ones do when a double
    # printed them. NaN and infinity are float64 values too.
    written = ["12.50", "-0", "123456789012345", "0.30000000000000004", "1e5"]
    portal = numeric_table(ckan_portal, *written, "NaN", "Infinity", None)

    snapshot = portal.resource("table-2").snapshot()

    column = snapshot.table.column("amount")
    assert column.type == pa.float64()
    assert column.to_pylist()[:5] == [float(value) for value in written]
    assert str(column.to_pylist()[5]) == "nan"
    assert column.to_pylist()[6:] == [float("inf"), None]
    assert json.loads(snapshot.info.details["schema"]) == {
        "_id": "int64",
        "amount": "double",
    }


@pytest.mark.parametrize(
    "value",
    ["9007199254740993", "0.12345678901234567", "0.30000000000000001", "1e400"],
)
def test_a_numeric_value_float64_would_round_fails_the_snapshot(
    ckan_portal: FakeCkanPortal, value: str
) -> None:
    portal = numeric_table(ckan_portal, "9007199254740992", value)

    with pytest.raises(
        SourceError,
        match=re.escape(
            f"column 'amount': {value!r} would change if read as float64, the "
            "type for CKAN's numeric; declare the column's type in schema=: "
            "pa.float64() to accept the rounding, a pa.decimal128 with enough "
            "digits, or pa.string() to keep the text"
        ),
    ):
        portal.resource("table-2").snapshot()


@pytest.mark.parametrize(
    ("declared", "expected"),
    [
        (pa.decimal128(20, 0), [Decimal(9007199254740992), Decimal(9007199254740993)]),
        (pa.string(), ["9007199254740992", "9007199254740993"]),
        (pa.float64(), [9007199254740992.0, 9007199254740992.0]),
    ],
    ids=["decimal", "text", "float64_accepts_the_rounding"],
)
def test_a_declared_type_for_a_numeric_column_is_used_as_declared(
    ckan_portal: FakeCkanPortal, declared: pa.DataType, expected: list[object]
) -> None:
    portal = numeric_table(ckan_portal, "9007199254740992", "9007199254740993")

    table = portal.resource("table-2", schema={"amount": declared}).snapshot().table

    assert table.column("amount").type == declared
    assert table.column("amount").to_pylist() == expected


def test_an_explicit_reader_reads_a_numeric_column_its_own_way(
    ckan_portal: FakeCkanPortal,
) -> None:
    portal = numeric_table(ckan_portal, "9007199254740993")

    table = portal.resource("table-2", format=Csv()).snapshot().table

    assert table.column("amount").to_pylist() == ["9007199254740993"]


def test_a_numeric_value_that_is_not_a_number_fails_naming_its_column(
    ckan_portal: FakeCkanPortal,
) -> None:
    portal = numeric_table(ckan_portal, "12", "twelve")

    with pytest.raises(SourceError, match=r"^column 'amount': .*'twelve'"):
        portal.resource("table-2").snapshot()


def test_a_table_snapshot_records_its_dump_and_fingerprint_but_no_time(
    portal: Ckan, ckan_portal: FakeCkanPortal
) -> None:
    info = portal.resource("table-1").snapshot().info

    assert info.source == f"{ckan_portal.url}/datastore/dump/table-1"
    assert info.modified_at is None
    with urllib.request.urlopen(info.source) as response:
        assert info.sha256 == hashlib.sha256(response.read()).hexdigest()


def test_a_table_that_changes_while_it_is_read_fails(
    portal: Ckan, ckan_portal: FakeCkanPortal
) -> None:
    table = ckan_portal.tables["table-1"]
    ckan_portal.during_dump = lambda: table.rows.append(("B02-4810001", 6))

    with pytest.raises(
        SourceError,
        match=re.escape(
            "the table changed while it was read (2 rows before, 3 after, "
            "2 received); the publisher may be updating it, so run again later"
        ),
    ):
        portal.resource("table-1").snapshot()


def test_an_estimated_row_count_cannot_verify_a_table(
    portal: Ckan, ckan_portal: FakeCkanPortal
) -> None:
    ckan_portal.estimated_totals = True

    with pytest.raises(SourceError, match="only estimated how many rows"):
        portal.resource("table-1").snapshot()
