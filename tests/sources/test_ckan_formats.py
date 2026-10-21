from pathlib import Path
from typing import Literal

import pyarrow as pa
import pytest
from support.ckan import FakeCkanPortal
from support.web import Response

from quollara.core.errors import SourceError
from quollara.core.format import Format, ReadResult
from quollara.formats import Csv, Parquet
from quollara.sources import Ckan, File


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


def test_datastore_default_and_explicit_csv_have_distinct_declared_interpretations(
    table_portal: Ckan,
) -> None:
    default = table_portal.resource("orders-1").snapshot()
    explicit = table_portal.resource("orders-1", format=Csv()).snapshot()

    assert default.table.to_pylist() == [
        {"code": "007", "quantity": 2},
        {"code": "008", "quantity": None},
    ]
    assert explicit.table.to_pylist() == [
        {"_id": "1", "code": "007", "quantity": "2"},
        {"_id": "2", "code": "008", "quantity": None},
    ]
    assert default.info.details["reader"] == "ckan_datastore"
    assert "reader" not in explicit.info.details
    assert default.info.source == explicit.info.source
    assert default.info.sha256 == explicit.info.sha256


def test_explicit_csv_shorthand_does_not_inherit_datastore_types(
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
    assert snapshot.table.schema == pa.schema(expected)
    assert snapshot.table["quantity"].to_pylist() == ["2", None]


@pytest.mark.parametrize("mode", ["table", "records"])
def test_same_reader_means_same_dump_interpretation_for_file_and_ckan(
    table_portal: Ckan,
    mode: Literal["table", "records"],
) -> None:
    csv = Csv(mode=mode)
    through_ckan = table_portal.resource("orders-1", format=csv).snapshot()
    through_file = File(through_ckan.info.source, format=csv).snapshot()

    assert through_ckan.table.equals(through_file.table)
    assert through_ckan.info.details == through_file.info.details
    assert through_ckan.info.sha256 == through_file.info.sha256


def test_records_header_is_excluded_from_datastore_count_verification(
    table_portal: Ckan,
) -> None:
    snapshot = table_portal.resource("orders-1", format=Csv(mode="records")).snapshot()

    assert snapshot.table.num_rows == 3
    assert snapshot.table["is_header"].to_pylist() == [True, False, False]
    assert snapshot.table["cells"][0].as_py() == ["_id", "code", "quantity"]


def test_records_mode_reports_structural_errors_without_dropping_them(
    table_portal: Ckan,
    ckan_portal: FakeCkanPortal,
) -> None:
    raw = b"_id,code,quantity\n1,007,extra,2\n2,008,\n"
    ckan_portal.web.serve("/datastore/dump/orders-1", Response(raw))

    diagnostic = table_portal.resource(
        "orders-1", format=Csv(mode="records")
    ).snapshot()

    assert diagnostic.table["parse_status"].to_pylist() == [
        "ok",
        "field_count_mismatch",
        "ok",
    ]
    assert diagnostic.table["raw_text"][1].as_py() == "1,007,extra,2\n"
    with pytest.raises(SourceError):
        table_portal.resource("orders-1").snapshot()


def test_records_mode_still_verifies_complete_data_record_count(
    table_portal: Ckan,
    ckan_portal: FakeCkanPortal,
) -> None:
    ckan_portal.web.serve(
        "/datastore/dump/orders-1", Response(b"_id,code,quantity\n1,007,2\n")
    )

    with pytest.raises(SourceError, match="2 rows before, 2 after, 1 received"):
        table_portal.resource("orders-1", format=Csv(mode="records")).snapshot()


@pytest.mark.parametrize("mode", ["table", "records"])
def test_explicit_reader_does_not_bypass_before_after_count_verification(
    table_portal: Ckan,
    ckan_portal: FakeCkanPortal,
    mode: Literal["table", "records"],
) -> None:
    table = ckan_portal.tables["orders-1"]
    ckan_portal.during_dump = lambda: table.rows.append(("009", 7))

    with pytest.raises(SourceError, match="2 rows before, 3 after, 2 received"):
        table_portal.resource("orders-1", format=Csv(mode=mode)).snapshot()


def test_reader_override_never_selects_the_stale_upload(
    table_portal: Ckan,
    ckan_portal: FakeCkanPortal,
) -> None:
    snapshot = table_portal.resource("orders-1", format=Csv(mode="records")).snapshot()

    assert snapshot.info.source.endswith("/datastore/dump/orders-1")
    assert not any("old-upload" in request for request in ckan_portal.web.requests)


def test_explicit_csv_can_check_values_the_declared_type_cannot_parse(
    table_portal: Ckan,
    ckan_portal: FakeCkanPortal,
) -> None:
    ckan_portal.tables["orders-1"].rows[0] = ("007", "invalid")

    with pytest.raises(SourceError, match="not a valid int64"):
        table_portal.resource("orders-1").snapshot()
    table = table_portal.resource("orders-1", format=Csv()).snapshot().table
    assert table["quantity"].to_pylist() == ["invalid", None]


@pytest.mark.parametrize("format", [Parquet(), "parquet"])
def test_datastore_rejects_a_parquet_reader(
    table_portal: Ckan,
    format: Format | Literal["parquet"],
) -> None:
    with pytest.raises(SourceError, match="datastore dump is CSV"):
        table_portal.resource("orders-1", format=format).snapshot()


def test_datastore_rejects_archive_selection(table_portal: Ckan) -> None:
    with pytest.raises(SourceError, match="not a ZIP archive"):
        table_portal.resource("orders-1", member="orders.csv").snapshot()


@pytest.mark.parametrize(("encoding", "delimiter"), [("cp1252", None), (None, ";")])
def test_datastore_default_cannot_silently_ignore_read_options(
    table_portal: Ckan,
    encoding: str | None,
    delimiter: str | None,
) -> None:
    with pytest.raises(SourceError, match="choose an explicit Csv format"):
        table_portal.resource(
            "orders-1", encoding=encoding, delimiter=delimiter
        ).snapshot()


def test_explicit_csv_options_are_used_for_the_datastore_dump(
    table_portal: Ckan,
    ckan_portal: FakeCkanPortal,
) -> None:
    body = b"_id;code;quantity\n1;caf\xe9;2\n2;008;\n"
    ckan_portal.web.serve("/datastore/dump/orders-1", Response(body))
    csv = Csv(delimiter=";", encoding="cp1252", schema={"quantity": pa.int64()})

    snapshot = table_portal.resource("orders-1", format=csv).snapshot()

    assert snapshot.table.to_pylist() == [
        {"_id": "1", "code": "café", "quantity": 2},
        {"_id": "2", "code": "008", "quantity": None},
    ]
    assert snapshot.info.details["encoding"] == "cp1252"
    assert snapshot.info.details["delimiter"] == ";"


class DiagnosticCsv:
    def read(self, path: Path) -> ReadResult:
        return Csv(mode="records").read(path)


def test_a_custom_format_can_interpret_the_datastore_dump(table_portal: Ckan) -> None:
    snapshot = table_portal.resource("orders-1", format=DiagnosticCsv()).snapshot()

    assert snapshot.table.num_rows == 3
    assert snapshot.table["record_number"].to_pylist() == [1, 2, 3]


def test_legacy_keywords_cannot_be_ignored_beside_a_format_object(
    table_portal: Ckan,
) -> None:
    with pytest.raises(ValueError, match="format"):
        table_portal.resource("orders-1", format=Csv(), encoding="utf-8")
