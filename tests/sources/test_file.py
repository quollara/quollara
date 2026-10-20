import contextlib
import gzip
import hashlib
import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quollara.core.errors import SourceError
from quollara.sources import File

MODIFIED = datetime(2026, 10, 17, 6, 11, 21, tzinfo=UTC)


def write(path: Path, content: str | bytes) -> Path:
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    os.utime(path, (MODIFIED.timestamp(), MODIFIED.timestamp()))
    return path


def rows(dataset: File) -> list[dict[str, Any]]:
    return dataset.snapshot().table.to_pylist()


# Creating a file dataset


def test_creating_a_file_reads_nothing(tmp_path: Path) -> None:
    dataset = File(tmp_path / "not-yet-written.csv")

    with pytest.raises(SourceError, match="No such file"):
        dataset.snapshot()


def test_an_explicit_format_overrides_the_extension(tmp_path: Path) -> None:
    path = write(tmp_path / "orders.txt", "order_id\n7\n")

    assert rows(File(path, format="csv")) == [{"order_id": "7"}]


def test_the_format_is_inferred_from_the_extension_in_any_case(
    tmp_path: Path,
) -> None:
    write(tmp_path / "orders.CSV", "order_id\n7\n")
    pq.write_table(pa.table({"order_id": [7]}), tmp_path / "orders.pq")

    assert rows(File(tmp_path / "orders.CSV")) == [{"order_id": "7"}]
    assert rows(File(tmp_path / "orders.pq")) == [{"order_id": 7}]


def test_an_unknown_extension_needs_an_explicit_format() -> None:
    with pytest.raises(ValueError, match="pass format='csv' or format='parquet'"):
        File("orders.txt")


def test_an_unknown_format_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown format 'xlsx'"):
        File("orders.xlsx", format="xlsx")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "options",
    [{"schema": {"a": pa.int64()}}, {"null_values": ["NA"]}, {"delimiter": ";"}],
    ids=["schema", "null_values", "delimiter"],
)
def test_csv_options_are_rejected_for_parquet(options: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="apply to CSV files only"):
        File("orders.parquet", **options)


def test_the_delimiter_is_one_character() -> None:
    with pytest.raises(ValueError, match="single character"):
        File("orders.csv", delimiter=";;")


def test_null_values_are_a_sequence_not_a_string() -> None:
    with pytest.raises(TypeError, match="such as \\['NA'\\]"):
        File("orders.csv", null_values="NA")


def test_schema_types_are_pyarrow_types() -> None:
    with pytest.raises(TypeError, match=r"schema\['quantity'\] is a type"):
        File("orders.csv", schema={"quantity": int})  # type: ignore[dict-item]


@pytest.mark.parametrize("location", ["sftp://host/orders.csv", "s3://bucket/a.csv"])
def test_only_local_paths_and_http_urls_are_read(location: str) -> None:
    scheme = location.split(":")[0]

    with pytest.raises(ValueError, match=f"cannot read {scheme}:// locations"):
        File(location)


def test_the_name_defaults_to_the_file_name(tmp_path: Path) -> None:
    assert File(tmp_path / "orders.csv").name == "orders.csv"
    assert File(tmp_path / "orders.csv", name="orders").name == "orders"


def test_an_empty_name_is_rejected() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        File("orders.csv", name="")


@pytest.mark.parametrize(
    ("location", "options"),
    [
        ("orders.csv.gz", {}),
        ("orders.csv.gz", {"format": "csv"}),
        ("orders.csv.bz2", {"format": "csv"}),
        ("orders.parquet.zip", {"format": "parquet"}),
        ("https://example.org/orders.csv.gz?version=7", {"format": "csv"}),
    ],
    ids=["gz", "gz as csv", "bz2", "zip", "url"],
)
def test_compressed_files_are_rejected_when_created(
    location: str, options: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="is compressed; compressed files are not"):
        File(location, **options)


@pytest.mark.parametrize("name", ["orders.csv", "orders.parquet"])
def test_gzip_content_is_rejected_whatever_the_name(tmp_path: Path, name: str) -> None:
    path = write(tmp_path / name, gzip.compress(b"code\nA\n"))

    with pytest.raises(SourceError, match="the file is gzip-compressed"):
        File(path).snapshot()


# CSV: text unless declared


def test_csv_columns_are_text_exactly_as_written(tmp_path: Path) -> None:
    dataset = File(write(tmp_path / "orders.csv", "code,quantity,note\n01234,5,NA\n"))

    table = dataset.snapshot().table

    assert table.schema == pa.schema(
        [("code", pa.string()), ("quantity", pa.string()), ("note", pa.string())]
    )
    assert table.to_pylist() == [{"code": "01234", "quantity": "5", "note": "NA"}]


def test_only_an_empty_field_is_missing_by_default(tmp_path: Path) -> None:
    dataset = File(write(tmp_path / "orders.csv", 'a,b,c\n,"",NA\n'))

    assert rows(dataset) == [{"a": None, "b": None, "c": "NA"}]


def test_null_values_add_markers_for_missing_values(tmp_path: Path) -> None:
    path = write(tmp_path / "orders.csv", "a,b,c\nNA,-,x\n")

    assert rows(File(path, null_values=["NA", "-"])) == [
        {"a": None, "b": None, "c": "x"}
    ]


def test_declared_columns_are_parsed_as_their_type(tmp_path: Path) -> None:
    path = write(
        tmp_path / "orders.csv",
        "code,quantity,shipped,paid\n01234,5,2026-10-17,true\n00501,,,false\n",
    )
    schema: dict[str, pa.DataType] = {
        "quantity": pa.int64(),
        "shipped": pa.date32(),
        "paid": pa.bool_(),
    }

    table = File(path, schema=schema).snapshot().table

    assert table.schema == pa.schema([("code", pa.string()), *schema.items()])
    assert table.to_pylist() == [
        {"code": "01234", "quantity": 5, "shipped": date(2026, 10, 17), "paid": True},
        {"code": "00501", "quantity": None, "shipped": None, "paid": False},
    ]


def test_a_value_that_does_not_fit_its_declared_type_fails(tmp_path: Path) -> None:
    path = write(tmp_path / "orders.csv", "code,quantity\nA,5\nB,12A\n")

    with pytest.raises(
        SourceError, match="column 'quantity': '12A' is not a valid int64"
    ):
        File(path, schema={"quantity": pa.int64()}).snapshot()


def test_a_declared_column_the_file_lacks_fails(tmp_path: Path) -> None:
    path = write(tmp_path / "orders.csv", "code,quantity\nA,5\n")

    with pytest.raises(
        SourceError,
        match="schema names column 'Quantity', which the file does not have; "
        "its columns: code, quantity",
    ):
        File(path, schema={"Quantity": pa.int64()}).snapshot()


def test_another_delimiter(tmp_path: Path) -> None:
    path = write(tmp_path / "orders.csv", "code;quantity\nA;5\n")

    assert rows(File(path, delimiter=";")) == [{"code": "A", "quantity": "5"}]


def test_quoted_fields_keep_delimiters_and_newlines(tmp_path: Path) -> None:
    path = write(tmp_path / "orders.csv", 'address,note\n"1 King St, #2","a\nb"\n')

    assert rows(File(path)) == [{"address": "1 King St, #2", "note": "a\nb"}]


def test_a_byte_order_mark_is_not_part_of_the_first_name(tmp_path: Path) -> None:
    path = write(tmp_path / "orders.csv", b"\xef\xbb\xbfcode\nA\n")

    assert rows(File(path)) == [{"code": "A"}]


def test_a_header_without_rows_is_an_empty_table(tmp_path: Path) -> None:
    table = File(write(tmp_path / "orders.csv", "code,quantity\n")).snapshot().table

    assert table.num_rows == 0
    assert table.schema.names == ["code", "quantity"]


def test_an_empty_file_fails(tmp_path: Path) -> None:
    with pytest.raises(SourceError, match="could not read the CSV: Empty CSV file"):
        File(write(tmp_path / "orders.csv", "")).snapshot()


# Parquet


def test_parquet_keeps_its_own_types(tmp_path: Path) -> None:
    written = pa.table(
        {
            "quantity": pa.array([5, None], pa.int32()),
            "shipped": pa.array([date(2026, 10, 17), None], pa.date32()),
            "tags": pa.array([["a"], None], pa.list_(pa.string())),
        }
    )
    pq.write_table(written, tmp_path / "orders.parquet")

    table = File(tmp_path / "orders.parquet").snapshot().table

    assert table.schema.remove_metadata() == written.schema
    assert table.equals(written)


def test_a_file_that_is_not_parquet_fails(tmp_path: Path) -> None:
    path = write(tmp_path / "orders.parquet", "order_id\n7\n")

    with pytest.raises(SourceError, match="could not read the Parquet file"):
        File(path).snapshot()


# What the snapshot records


def test_the_snapshot_records_path_modification_time_and_fingerprint(
    tmp_path: Path,
) -> None:
    content = b"code\n01234\n"
    path = write(tmp_path / "orders.csv", content)

    info = File(path).snapshot().info

    assert info.source == str(path)
    assert info.modified_at == MODIFIED
    assert info.sha256 == hashlib.sha256(content).hexdigest()


def test_a_relative_path_is_recorded_as_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path / "orders.csv", "code\nA\n")
    monkeypatch.chdir(tmp_path)

    assert File("orders.csv").snapshot().info.source == str(tmp_path / "orders.csv")


@pytest.mark.parametrize(
    "content", ["code\nA\n", ""], ids=["after a snapshot", "after a failure"]
)
def test_the_temporary_copy_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    dataset = File(write(tmp_path / "orders.csv", content))

    with contextlib.suppress(SourceError):
        dataset.snapshot()

    assert list(scratch.iterdir()) == []


# Files that cannot be snapshotted


def test_a_missing_file_fails_naming_it(tmp_path: Path) -> None:
    path = tmp_path / "orders.csv"

    with pytest.raises(SourceError, match=f"{path}: No such file or directory"):
        File(path).snapshot()


def test_a_directory_fails(tmp_path: Path) -> None:
    (tmp_path / "orders.csv").mkdir()

    with pytest.raises(SourceError, match="Is a directory"):
        File(tmp_path / "orders.csv").snapshot()


def test_a_file_that_changes_while_it_is_read_fails(tmp_path: Path) -> None:
    path = write(tmp_path / "orders.csv", "code\nA\n")
    calls = 0

    def stat_then_append(target: Path) -> os.stat_result:
        # The second status check comes after the copy: append a row first,
        # as a process still writing the file would.
        nonlocal calls
        calls += 1
        if calls == 2:
            with target.open("ab") as file:
                file.write(b"B\n")
        return target.stat()

    with (
        patch(
            "quollara.sources._fetch._stat", autospec=True, side_effect=stat_then_append
        ),
        pytest.raises(SourceError, match="the file changed while it was read"),
    ):
        File(path).snapshot()
