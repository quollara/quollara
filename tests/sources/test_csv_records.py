import gzip
import hashlib
from pathlib import Path

import pytest
from support.web import LocalWebServer, Response

import quollara as qa
from quollara.core.errors import SourceError
from quollara.core.ir import col
from quollara.formats import Csv
from quollara.sources import File


def test_diagnostic_records_preserve_wrong_width_blank_and_multiline_records(
    tmp_path: Path,
) -> None:
    raw = 'id,note\r\n1,"line one\r\nline two"\r\n2,extra,field\n3\r\n\r\n4,""\n5,NA'
    path = tmp_path / "records.csv"
    path.write_bytes(raw.encode())

    snapshot = File(path, format=Csv(mode="records")).snapshot()
    rows = snapshot.table.to_pylist()

    assert rows == [
        {
            "record_number": 1,
            "line_start": 1,
            "line_end": 1,
            "is_header": True,
            "raw_text": "id,note\r\n",
            "cells": ["id", "note"],
            "field_count": 2,
            "expected_fields": 2,
            "parse_status": "ok",
        },
        {
            "record_number": 2,
            "line_start": 2,
            "line_end": 3,
            "is_header": False,
            "raw_text": '1,"line one\r\nline two"\r\n',
            "cells": ["1", "line one\r\nline two"],
            "field_count": 2,
            "expected_fields": 2,
            "parse_status": "ok",
        },
        {
            "record_number": 3,
            "line_start": 4,
            "line_end": 4,
            "is_header": False,
            "raw_text": "2,extra,field\n",
            "cells": ["2", "extra", "field"],
            "field_count": 3,
            "expected_fields": 2,
            "parse_status": "field_count_mismatch",
        },
        {
            "record_number": 4,
            "line_start": 5,
            "line_end": 5,
            "is_header": False,
            "raw_text": "3\r\n",
            "cells": ["3"],
            "field_count": 1,
            "expected_fields": 2,
            "parse_status": "field_count_mismatch",
        },
        {
            "record_number": 5,
            "line_start": 6,
            "line_end": 6,
            "is_header": False,
            "raw_text": "\r\n",
            "cells": [],
            "field_count": 0,
            "expected_fields": 2,
            "parse_status": "field_count_mismatch",
        },
        {
            "record_number": 6,
            "line_start": 7,
            "line_end": 7,
            "is_header": False,
            "raw_text": '4,""\n',
            "cells": ["4", ""],
            "field_count": 2,
            "expected_fields": 2,
            "parse_status": "ok",
        },
        {
            "record_number": 7,
            "line_start": 8,
            "line_end": 8,
            "is_header": False,
            "raw_text": "5,NA",
            "cells": ["5", "NA"],
            "field_count": 2,
            "expected_fields": 2,
            "parse_status": "ok",
        },
    ]
    assert "".join(row["raw_text"] for row in rows) == raw
    assert snapshot.info.sha256 == hashlib.sha256(raw.encode()).hexdigest()


def test_regular_file_source_remains_strict(tmp_path: Path) -> None:
    path = tmp_path / "records.csv"
    path.write_text("id,note\n1,extra,field\n2,ok\n")

    with pytest.raises(SourceError):
        File(path).snapshot()
    assert File(path, format=Csv(mode="records")).snapshot().table.num_rows == 3


@pytest.mark.parametrize(
    "raw", ['id,note\n1,"unterminated\n2,unknown\n', 'id,note\n1,"quoted"junk\n']
)
def test_ambiguous_or_invalid_quoting_never_yields_partial_snapshot(
    tmp_path: Path, raw: str
) -> None:
    path = tmp_path / "records.csv"
    path.write_text(raw)
    with pytest.raises(SourceError, match=r"physical line 2.*no partial snapshot"):
        File(path, format=Csv(mode="records")).snapshot()


@pytest.mark.parametrize(
    ("raw", "expected"), [(b"", []), (b"id,note\n", [["id", "note"]]), (b"\n", [[]])]
)
def test_empty_file_and_header_only_are_diagnostic_snapshots(
    tmp_path: Path, raw: bytes, expected: list[list[str]]
) -> None:
    path = tmp_path / "records.csv"
    path.write_bytes(raw)
    table = File(path, format=Csv(mode="records")).snapshot().table

    assert table["cells"].to_pylist() == expected
    assert "parse_status" in table.column_names


def test_escaped_quotes_delimiters_and_nuls_are_preserved(tmp_path: Path) -> None:
    path = tmp_path / "records.csv"
    path.write_bytes(b'a;b\n1;"hello; ""world""\x00"\n')

    rows = (
        File(path, format=Csv(mode="records", delimiter=";"))
        .snapshot()
        .table.to_pylist()
    )

    assert rows[1]["cells"] == ["1", 'hello; "world"\x00']
    assert rows[1]["raw_text"] == '1;"hello; ""world""\x00"\n'


def test_diagnostic_decode_is_strict(tmp_path: Path) -> None:
    path = tmp_path / "records.csv"
    path.write_bytes(b"name\ncaf\xe9\n")

    with pytest.raises(SourceError, match="no partial snapshot"):
        File(path, format=Csv(mode="records")).snapshot()
    assert File(path, format=Csv(mode="records", encoding="cp1252")).snapshot().table[
        "cells"
    ].to_pylist() == [["name"], ["café"]]


def test_gzip_is_not_misread_as_diagnostic_csv(tmp_path: Path) -> None:
    path = tmp_path / "records.csv"
    path.write_bytes(gzip.compress(b"id\n1\n"))

    with pytest.raises(SourceError, match="gzip-compressed"):
        File(path, format=Csv(mode="records", encoding="latin1")).snapshot()


def test_each_record_can_be_checked_and_exported_with_ordinary_rules(
    tmp_path: Path,
) -> None:
    path = tmp_path / "records.csv"
    path.write_text("id,note\n1,extra,field\n2,ok\n")
    suite = qa.Suite(
        "CSV structure",
        dataset=File(path, format=Csv(mode="records")),
        checks=[qa.rules.InSet("parse_status", ["ok"], where=~col("is_header"))],
    )
    destination = qa.export.Memory()

    result = qa.run(suite, failing_rows=destination)

    assert result.row_count == 3
    assert result.checks[0].failing_count == 1
    assert result.checks[0].applies_to == 2
    # Nested cells remain intact in the exported evidence, despite scalar checks.
    assert result.checks[0].exported_rows == 1
    assert destination.all()["cells"].to_pylist() == [["1", "extra", "field"]]
    assert destination.all()["raw_text"].to_pylist() == ["1,extra,field\n"]


def test_batches_do_not_lose_records_or_change_locations(tmp_path: Path) -> None:
    path = tmp_path / "records.csv"
    path.write_text("id\n" + "1\n" * 10_003)

    table = File(path, format=Csv(mode="records")).snapshot().table

    assert table.num_rows == 10_004
    assert table["record_number"][-1].as_py() == 10_004
    assert table["line_start"][-1].as_py() == 10_004
    assert table["raw_text"][-1].as_py() == "1\n"


def test_http_csv_records_retains_all_records(web_server: LocalWebServer) -> None:
    body = b"id,note\n1,extra,field\n2,ok\n"
    url = web_server.serve("/records.csv", Response(body))

    snapshot = File(url, format=Csv(mode="records")).snapshot()

    assert snapshot.table.num_rows == 3
    assert snapshot.info.source == url
    assert snapshot.info.sha256 == hashlib.sha256(body).hexdigest()
    assert web_server.requests == ["/records.csv"]
