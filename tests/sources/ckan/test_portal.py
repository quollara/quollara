import hashlib
import json
import urllib.request
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.archives import BUNDLE, Bundle, archive_bytes
from support.ckan import LICENCES_CSV, FakeCkanPortal
from support.datasets import typed
from support.web import LocalWebServer, Response

from quollara.core.errors import ErrorType, SourceError
from quollara.core.format import Format, ReadResult
from quollara.core.result import (
    Consistency,
    FingerprintCovers,
    FingerprintKind,
    SourceKind,
)
from quollara.formats import Csv, Parquet
from quollara.sources import Ckan, CkanResource, File


@pytest.fixture
def table_portal(ckan_portal: FakeCkanPortal) -> Ckan:
    ckan_portal.add_table(
        "orders",
        "orders-1",
        name="Orders",
        fields=[("code", "text"), ("quantity", "int4")],
        rows=[["007", 2], ["008", None]],
    )
    return Ckan(ckan_portal.url)


class CodesCsv:
    def read(self, path: Path) -> ReadResult:
        parsed = Csv().read(path)
        return ReadResult(parsed.table.select(["code"]), parsed.details)


class TestCkan:
    def test_creating_a_portal_or_a_resource_contacts_nothing(self) -> None:
        resource = Ckan("http://127.0.0.1:9/").resource("file-1")

        with pytest.raises(SourceError, match="could not reach the server") as failure:
            resource.snapshot()

        assert failure.value.error_type == ErrorType.UNAVAILABLE

    def test_a_portal_url_is_http_or_https(self) -> None:
        with pytest.raises(ValueError, match="starts with http:// or https://"):
            Ckan("ckan.example.org")

    def test_shows_its_url_without_a_password(self) -> None:
        portal = Ckan("https://reader:secret@ckan.example.org")

        assert repr(portal) == "Ckan('https://reader:***@ckan.example.org')"

    def test_resources_lists_names_formats_and_kinds(self, portal: Ckan) -> None:
        resources = portal.resources("licences")

        assert [(r.id, r.name, r.format, r.kind) for r in resources] == [
            ("table-1", "Licences data", "CSV", "table"),
            ("file-1", "Licences data.csv", "CSV", "file"),
        ]
        assert repr(resources[1]) == (
            "CkanResource(name='Licences data.csv', id='file-1', format='CSV', "
            "kind='file')"
        )

    def test_listing_an_unknown_dataset_fails(
        self, portal: Ckan, ckan_portal: FakeCkanPortal
    ) -> None:
        with pytest.raises(SourceError) as failure:
            portal.resources("nope")

        error = failure.value
        assert str(error) == (
            f"{ckan_portal.url}/api/3/action/package_show: HTTP 404 "
            "while requesting dataset 'nope': Not found: Dataset was not found."
        )
        assert error.__notes__ == ["Check the requested ID and API endpoint."]
        assert (error.error_type, error.engine_code, error.details) == (
            ErrorType.NOT_FOUND,
            "Not Found Error",
            {"http_status": 404},
        )

    @pytest.mark.parametrize("subject", ["dataset", "resource"])
    @pytest.mark.parametrize(
        ("status", "reason", "error_type"),
        [
            (401, "Unauthorized", ErrorType.PERMISSION_DENIED),
            (403, "Forbidden", ErrorType.PERMISSION_DENIED),
            (404, "Not Found", ErrorType.NOT_FOUND),
            (500, "Internal Server Error", ErrorType.UNAVAILABLE),
        ],
    )
    def test_http_errors_without_ckan_json_name_the_status_subject_and_endpoint(
        self,
        web_server: LocalWebServer,
        subject: str,
        status: int,
        reason: str,
        error_type: ErrorType,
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

        error = failure.value
        assert str(error) == (
            f"{endpoint}: HTTP {status} while requesting {subject} 'nope': {reason}"
        )
        assert (error.error_type, error.engine_code, error.details) == (
            error_type,
            None,
            {"http_status": status},
        )
        assert error.helps == (
            "Check the requested ID and API endpoint." if status == 404 else None
        )

    @pytest.mark.parametrize("status", [200, 400, 403, 500])
    @pytest.mark.parametrize(
        "error",
        ["Permission denied", {"message": "Permission denied", "__type": "Denied"}],
    )
    def test_keeps_ckan_error_details(
        self, web_server: LocalWebServer, status: int, error: object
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
        code = error["__type"] if isinstance(error, dict) else None
        assert failure.value.engine_code == code

    def test_http_failure_cannot_be_overridden_by_a_success_envelope(
        self,
        web_server: LocalWebServer,
    ) -> None:
        web_server.serve(
            "/api/3/action/package_show",
            Response(b'{"success": true, "result": {"resources": []}}', status=500),
        )

        with pytest.raises(SourceError, match=r"HTTP 500.*Internal Server Error"):
            Ckan(web_server.url("")).resources("licences")

    def test_a_server_that_is_not_ckan_fails_clearly(
        self, web_server: LocalWebServer
    ) -> None:
        web_server.serve("/api/3/action/package_show", Response(b"<html>hello</html>"))

        with pytest.raises(
            SourceError, match=r"not a CKAN API response; is .* a CKAN"
        ) as failure:
            Ckan(web_server.url("")).resources("licences")

        assert failure.value.error_type == ErrorType.NOT_FOUND


class TestCkanResource:
    def test_a_custom_reader_gets_a_ckan_zip_container_as_is(
        self,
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

    @pytest.mark.parametrize("metadata_format", ["ZIP", "CSV", ""])
    def test_a_zip_file_selects_its_member_and_decodes_it_as_a_file_does(
        self, ckan_portal: FakeCkanPortal, metadata_format: str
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
        assert snapshot.info.name == url
        assert snapshot.info.fingerprint == hashlib.sha256(payload).hexdigest()
        assert snapshot.info.files[0].sha256 == hashlib.sha256(body).hexdigest()
        assert (
            snapshot.info.details["member_sha256"]
            == hashlib.sha256(payload).hexdigest()
        )

    def test_a_zip_listed_as_zip_needs_no_extension_in_its_url(
        self, ckan_portal: FakeCkanPortal
    ) -> None:
        ckan_portal.add_file(
            "orders",
            "orders-1",
            archive_bytes({"records.csv": b"id\n1\n"}),
            name="Orders",
            file_format="ZIP",
            file_name="download",
        )

        assert Ckan(ckan_portal.url).resource("orders-1").snapshot().table.num_rows == 1

    def test_a_member_without_an_extension_is_read_in_the_given_format(
        self,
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
    def test_a_table_refuses_options_only_files_have(
        self,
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

        with pytest.raises(SourceError, match=message) as failure:
            resource.snapshot()

        assert failure.value.error_type == ErrorType.INVALID_DEFINITION

    def test_a_table_refuses_a_format_other_than_its_dumps(
        self, ckan_portal: FakeCkanPortal
    ) -> None:
        ckan_portal.add_table(
            "orders", "orders-1", name="Orders", fields=[("id", "text")], rows=[["1"]]
        )

        with pytest.raises(SourceError, match="datastore dump is CSV"):
            Ckan(ckan_portal.url).resource("orders-1", format="parquet").snapshot()

    def test_csv_options_are_checked_when_a_resource_is_created(
        self, portal: Ckan
    ) -> None:
        with pytest.raises(ValueError, match="single character"):
            portal.resource("file-1", delimiter=";;")

    def test_a_resource_is_named_by_its_id_unless_named(self, portal: Ckan) -> None:
        assert portal.resource("file-1").name == "file-1"
        assert portal.resource("file-1", name="licences").name == "licences"

    def test_an_empty_resource_id_is_rejected(self, portal: Ckan) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            portal.resource("")

    def test_an_empty_name_is_rejected(self, portal: Ckan) -> None:
        with pytest.raises(ValueError, match="name must be a non-empty string"):
            portal.resource("file-1", name="")

    def test_a_resource_created_by_id_does_not_know_its_format_or_kind(
        self,
        portal: Ckan,
    ) -> None:
        resource = portal.resource("file-1")

        assert (resource.format, resource.kind) == (None, None)
        assert repr(resource) == "CkanResource(name='file-1', id='file-1')"

    def test_listed_resources_are_ready_to_check(self, portal: Ckan) -> None:
        listed = portal.resources("licences")[1]

        assert isinstance(listed, CkanResource)
        assert listed.snapshot().table.num_rows == 2

    def test_a_file_resource_is_read_like_a_file(self, portal: Ckan) -> None:
        resource = portal.resource("file-1", schema={"Ward": pa.int64()})

        table = typed(resource.snapshot())

        expected: dict[str, pa.DataType] = {
            "Licence No.": pa.string(),
            "Ward": pa.int64(),
        }
        assert table.schema == pa.schema(expected)
        assert table.to_pylist() == [
            {"Licence No.": "B02-4741962", "Ward": 5},
            {"Licence No.": "B02-4728645", "Ward": None},
        ]

    def test_a_file_snapshot_records_its_url_time_and_fingerprint(
        self, portal: Ckan, ckan_portal: FakeCkanPortal
    ) -> None:
        info = portal.resource("file-1").snapshot().info

        assert info.name == ckan_portal.resources["file-1"]["url"]
        assert info.modified_at == datetime(2026, 10, 17, 6, 11, 21, tzinfo=UTC)
        assert info.fingerprint == hashlib.sha256(LICENCES_CSV).hexdigest()
        assert info.kind is SourceKind.FILE
        assert info.fingerprint_kind is FingerprintKind.SHA256
        assert info.fingerprint_covers is FingerprintCovers.FILE
        assert info.consistency is Consistency.COPY
        assert info.data_as_of is not None
        assert info.taken_at is not None
        assert info.data_as_of <= info.taken_at

    def test_the_resource_format_wins_over_the_url(
        self, ckan_portal: FakeCkanPortal
    ) -> None:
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

    def test_without_a_resource_format_the_url_decides(
        self, ckan_portal: FakeCkanPortal
    ) -> None:
        ckan_portal.add_file(
            "licences",
            "file-3",
            LICENCES_CSV,
            name="Licences",
            file_format="",
            file_name="a.csv",
        )

        assert Ckan(ckan_portal.url).resource("file-3").snapshot().table.num_rows == 2

    @pytest.mark.parametrize(
        ("file_format", "file_name", "message", "error_type", "helps"),
        [
            (
                "XLSX",
                "licences.xlsx",
                "unknown format 'xlsx'; expected 'csv' or 'parquet'",
                ErrorType.NOT_SUPPORTED,
                None,
            ),
            (
                "CSV",
                "licences.csv.gz",
                "'licences.csv.gz' uses unsupported compression",
                ErrorType.NOT_SUPPORTED,
                "Decompress it first.",
            ),
            (
                "",
                "licences",
                "cannot tell the format of 'licences' from its extension",
                ErrorType.INVALID_DEFINITION,
                "Pass format='csv' or format='parquet'.",
            ),
        ],
        ids=["unsupported", "compressed", "unknown"],
    )
    def test_file_resources_that_cannot_be_read_fail_naming_the_resource(
        self,
        ckan_portal: FakeCkanPortal,
        file_format: str,
        file_name: str,
        message: str,
        error_type: ErrorType,
        helps: str | None,
    ) -> None:
        ckan_portal.add_file(
            "licences",
            "file-9",
            LICENCES_CSV,
            name="Licences",
            file_format=file_format,
            file_name=file_name,
        )

        with pytest.raises(SourceError) as failure:
            Ckan(ckan_portal.url).resource("file-9").snapshot()

        error = failure.value
        assert str(error) == f"resource 'file-9': {message}"
        assert (error.error_type, error.helps) == (error_type, helps)

    @pytest.mark.parametrize("url", ["", "ftp://example.org/licences.csv"])
    def test_a_file_resource_without_a_web_address_fails(
        self, ckan_portal: FakeCkanPortal, url: str
    ) -> None:
        ckan_portal.add_file(
            "licences", "file-9", LICENCES_CSV, name="Licences", file_format="CSV"
        )
        ckan_portal.resources["file-9"]["url"] = url

        with pytest.raises(
            SourceError, match="resource 'file-9' has no URL"
        ) as failure:
            Ckan(ckan_portal.url).resource("file-9").snapshot()

        assert failure.value.error_type == ErrorType.NOT_FOUND

    def test_a_missing_resource_fails(
        self, portal: Ckan, ckan_portal: FakeCkanPortal
    ) -> None:
        with pytest.raises(SourceError) as failure:
            portal.resource("nope").snapshot()

        error = failure.value
        assert str(error) == (
            f"{ckan_portal.url}/api/3/action/resource_show: HTTP 404 "
            "while requesting resource 'nope': Not found: Resource was not found."
        )
        assert error.helps == "Check the requested ID and API endpoint."
        assert (error.error_type, error.engine_code) == (
            ErrorType.NOT_FOUND,
            "Not Found Error",
        )

    def test_each_snapshot_asks_the_portal_what_the_resource_is(
        self, portal: Ckan, ckan_portal: FakeCkanPortal
    ) -> None:
        resource = portal.resource("file-1")
        resource.snapshot()
        resource.snapshot()

        shows = [r for r in ckan_portal.web.requests if "resource_show" in r]
        assert len(shows) == 2

    def test_a_table_is_read_from_its_dump_with_the_declared_types(
        self, portal: Ckan
    ) -> None:
        table = typed(portal.resource("table-1").snapshot())

        expected: dict[str, pa.DataType] = {
            "Licence No.": pa.string(),
            "Ward": pa.int64(),
        }
        assert table.schema == pa.schema(expected)
        assert table.to_pylist() == [
            {"Licence No.": "B02-4741962", "Ward": 5},
            {"Licence No.": "B02-4728645", "Ward": None},
        ]

    def test_a_table_is_never_read_from_its_own_url(
        self, portal: Ckan, ckan_portal: FakeCkanPortal
    ) -> None:
        stale = urlsplit(ckan_portal.resources["table-1"]["url"]).path

        portal.resource("table-1").snapshot()

        assert "/datastore/dump/table-1" in ckan_portal.web.requests
        assert stale not in ckan_portal.web.requests

    def test_a_table_snapshot_records_dump_coverage_and_row_count_consistency(
        self, portal: Ckan, ckan_portal: FakeCkanPortal
    ) -> None:
        info = portal.resource("table-1").snapshot().info

        assert info.name == f"{ckan_portal.url}/datastore/dump/table-1"
        assert info.modified_at is None
        assert info.kind is SourceKind.TABLE
        assert info.fingerprint_kind is FingerprintKind.SHA256
        assert info.fingerprint_covers is FingerprintCovers.FILE
        assert info.consistency is Consistency.ROW_COUNT_CHECKED
        assert info.data_as_of is not None
        assert info.taken_at is not None
        assert info.data_as_of <= info.taken_at
        with urllib.request.urlopen(info.name) as response:
            assert info.fingerprint == hashlib.sha256(response.read()).hexdigest()

    def test_a_table_that_changes_while_it_is_read_fails(
        self, portal: Ckan, ckan_portal: FakeCkanPortal
    ) -> None:
        table = ckan_portal.tables["table-1"]
        ckan_portal.during_dump = lambda: table.rows.append(("B02-4810001", 6))

        with pytest.raises(SourceError) as failure:
            portal.resource("table-1").snapshot()

        error = failure.value
        assert str(error) == (
            "the table changed while it was read (2 rows before, 3 after, "
            "2 received); the publisher may be updating it"
        )
        assert (error.error_type, error.helps) == (
            ErrorType.UNAVAILABLE,
            "Run again later.",
        )

    def test_an_estimated_row_count_cannot_verify_a_table(
        self, portal: Ckan, ckan_portal: FakeCkanPortal
    ) -> None:
        ckan_portal.estimated_totals = True

        with pytest.raises(
            SourceError, match="only estimated how many rows"
        ) as failure:
            portal.resource("table-1").snapshot()

        assert failure.value.error_type == ErrorType.NOT_SUPPORTED

    def test_datastore_default_and_explicit_csv_have_distinct_declared_interpretations(
        self,
        table_portal: Ckan,
    ) -> None:
        default = table_portal.resource("orders-1").snapshot()
        explicit = table_portal.resource("orders-1", format=Csv()).snapshot()

        assert typed(default).to_pylist() == [
            {"code": "007", "quantity": 2},
            {"code": "008", "quantity": None},
        ]
        assert explicit.table.to_pylist() == [
            {"_id": "1", "code": "007", "quantity": "2"},
            {"_id": "2", "code": "008", "quantity": None},
        ]
        assert default.info.details["reader"] == "ckan_datastore"
        assert "reader" not in explicit.info.details
        assert default.info.name == explicit.info.name
        assert default.info.fingerprint == explicit.info.fingerprint

    def test_explicit_csv_shorthand_does_not_inherit_datastore_types(
        self,
        table_portal: Ckan,
    ) -> None:
        snapshot = table_portal.resource(
            "orders-1", format="csv", schema={"_id": pa.int64()}
        ).snapshot()

        expected: dict[str, pa.DataType] = {
            "_id": pa.int64(),
            "code": pa.string(),
            "quantity": pa.string(),
        }
        assert snapshot.schema == pa.schema(expected)
        assert snapshot.table["quantity"].to_pylist() == ["2", None]

    def test_same_reader_means_same_dump_interpretation_for_file_and_ckan(
        self,
        table_portal: Ckan,
    ) -> None:
        csv = Csv()
        through_ckan = table_portal.resource("orders-1", format=csv).snapshot()
        through_file = File(through_ckan.info.name, format=csv).snapshot()

        assert through_ckan.table.equals(through_file.table)
        assert through_ckan.info.details == through_file.info.details
        assert through_ckan.info.fingerprint == through_file.info.fingerprint

    def test_malformed_datastore_dump_fails_for_default_and_explicit_csv(
        self,
        table_portal: Ckan,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        raw = b"_id,code,quantity\n1,007,extra,2\n2,008,\n"
        ckan_portal.web.serve("/datastore/dump/orders-1", Response(raw))

        for reader in (None, Csv()):
            with pytest.raises(SourceError, match="row 2 has 4"):
                table_portal.resource("orders-1", format=reader).snapshot()

    def test_explicit_csv_still_verifies_complete_data_record_count(
        self,
        table_portal: Ckan,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        ckan_portal.web.serve(
            "/datastore/dump/orders-1", Response(b"_id,code,quantity\n1,007,2\n")
        )

        with pytest.raises(SourceError, match="2 rows before, 2 after, 1 received"):
            table_portal.resource("orders-1", format=Csv()).snapshot()

    def test_explicit_reader_does_not_bypass_before_after_count_verification(
        self,
        table_portal: Ckan,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        table = ckan_portal.tables["orders-1"]
        ckan_portal.during_dump = lambda: table.rows.append(("009", 7))

        with pytest.raises(SourceError, match="2 rows before, 3 after, 2 received"):
            table_portal.resource("orders-1", format=Csv()).snapshot()

    def test_reader_override_never_selects_the_stale_upload(
        self,
        table_portal: Ckan,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        snapshot = table_portal.resource("orders-1", format=Csv()).snapshot()

        assert snapshot.info.name.endswith("/datastore/dump/orders-1")
        assert not any("old-upload" in request for request in ckan_portal.web.requests)

    def test_explicit_csv_can_check_values_the_declared_type_cannot_parse(
        self,
        table_portal: Ckan,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        ckan_portal.tables["orders-1"].rows[0] = ("007", "invalid")

        default = table_portal.resource("orders-1").snapshot()
        table = table_portal.resource("orders-1", format=Csv()).snapshot().table

        assert default.declared["quantity"].type == pa.int64()
        assert typed(default)["quantity"].to_pylist() == [None, None]
        assert table["quantity"].to_pylist() == ["invalid", None]

    @pytest.mark.parametrize("format", [Parquet(), "parquet"])
    def test_datastore_rejects_a_parquet_reader(
        self,
        table_portal: Ckan,
        format: Format | Literal["parquet"],
    ) -> None:
        with pytest.raises(SourceError, match="datastore dump is CSV") as failure:
            table_portal.resource("orders-1", format=format).snapshot()

        assert failure.value.error_type == ErrorType.INVALID_DEFINITION

    def test_datastore_rejects_archive_selection(self, table_portal: Ckan) -> None:
        with pytest.raises(SourceError, match="not a ZIP archive"):
            table_portal.resource("orders-1", member="orders.csv").snapshot()

    @pytest.mark.parametrize(("encoding", "delimiter"), [("cp1252", None), (None, ";")])
    def test_datastore_default_cannot_silently_ignore_read_options(
        self,
        table_portal: Ckan,
        encoding: str | None,
        delimiter: str | None,
    ) -> None:
        with pytest.raises(SourceError) as failure:
            table_portal.resource(
                "orders-1", encoding=encoding, delimiter=delimiter
            ).snapshot()

        error = failure.value
        assert (
            str(error) == "the default CKAN datastore reader requires UTF-8 and comma"
        )
        assert (error.error_type, error.helps) == (
            ErrorType.INVALID_DEFINITION,
            "Choose an explicit Csv format to read the dump differently.",
        )

    def test_explicit_csv_options_are_used_for_the_datastore_dump(
        self,
        table_portal: Ckan,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        body = b"_id;code;quantity\n1;caf\xe9;2\n2;008;\n"
        ckan_portal.web.serve("/datastore/dump/orders-1", Response(body))
        csv = Csv(delimiter=";", encoding="cp1252", schema={"quantity": pa.int64()})

        snapshot = table_portal.resource("orders-1", format=csv).snapshot()

        assert typed(snapshot).to_pylist() == [
            {"_id": "1", "code": "café", "quantity": 2},
            {"_id": "2", "code": "008", "quantity": None},
        ]
        assert snapshot.info.details["encoding"] == "cp1252"
        assert snapshot.info.details["delimiter"] == ";"

    def test_a_custom_format_can_interpret_the_datastore_dump(
        self, table_portal: Ckan
    ) -> None:
        snapshot = table_portal.resource("orders-1", format=CodesCsv()).snapshot()

        assert snapshot.table.to_pylist() == [{"code": "007"}, {"code": "008"}]

    def test_csv_options_cannot_be_ignored_beside_a_format_object(
        self,
        table_portal: Ckan,
    ) -> None:
        with pytest.raises(ValueError, match="format"):
            table_portal.resource("orders-1", format=Csv(), encoding="utf-8")
