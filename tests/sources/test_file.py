import contextlib
import gzip
import hashlib
import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq
import pytest
from support.archives import GZIPPED_CSV, GzipCsv, archive_bytes
from support.datasets import typed
from support.s3 import LocalS3
from support.web import LocalWebServer, Response

import quollara as qa
from quollara.core.errors import DatasetNotFoundError, ErrorType, SourceError
from quollara.core.format import ReadResult
from quollara.core.result import (
    Consistency,
    FingerprintCovers,
    FingerprintKind,
    SourceFile,
    SourceKind,
)
from quollara.formats import Csv
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import File

MODIFIED = datetime(2026, 10, 17, 6, 11, 21, tzinfo=UTC)


def write(path: Path, content: str | bytes) -> Path:
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    os.utime(path, (MODIFIED.timestamp(), MODIFIED.timestamp()))
    return path


def rows(dataset: File) -> list[dict[str, Any]]:
    return dataset.snapshot().table.to_pylist()


CSV = b"code,quantity\n01234,5\n"


LAST_MODIFIED = "Sat, 17 Oct 2026 06:11:21 GMT"


def parquet_bytes(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink)
    return sink.getvalue().to_pybytes()


class TestFile:
    def test_creating_a_file_reads_nothing(self, tmp_path: Path) -> None:
        dataset = File(tmp_path / "not-yet-written.csv")

        with pytest.raises(DatasetNotFoundError, match="no file"):
            dataset.snapshot()

    def test_an_explicit_format_overrides_the_extension(self, tmp_path: Path) -> None:
        path = write(tmp_path / "orders.txt", "order_id\n7\n")

        assert rows(File(path, format="csv")) == [{"order_id": "7"}]

    def test_the_format_is_inferred_from_the_extension_in_any_case(
        self,
        tmp_path: Path,
    ) -> None:
        write(tmp_path / "orders.CSV", "order_id\n7\n")
        pq.write_table(pa.table({"order_id": [7]}), tmp_path / "orders.pq")

        assert rows(File(tmp_path / "orders.CSV")) == [{"order_id": "7"}]
        assert rows(File(tmp_path / "orders.pq")) == [{"order_id": 7}]

    def test_an_unknown_extension_needs_an_explicit_format(self) -> None:
        with pytest.raises(ValueError, match="pass format='csv' or format='parquet'"):
            File("orders.txt")

    def test_an_unknown_format_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown format 'xlsx'"):
            File("orders.xlsx", format="xlsx")  # type: ignore[arg-type]

    @pytest.mark.parametrize("option", ["schema", "delimiter", "encoding"])
    def test_reading_options_belong_to_the_format(self, option: str) -> None:
        with pytest.raises(TypeError, match=option):
            File("orders.csv", **{option: None})

    def test_other_schemes_are_refused_naming_the_stores(self) -> None:
        with pytest.raises(ValueError, match="cannot read ftp://") as refused:
            File("ftp://h/a.csv")

        assert str(refused.value) == (
            "cannot read ftp:// locations; use a local path, an http(s) URL, or "
            "a store's URI: gcs://, gs://, s3://, s3a://, sftp://"
        )

    @pytest.mark.parametrize("location", ["s3://bucket", "gs://bucket/", "s3:///a.csv"])
    def test_a_stored_file_needs_a_bucket_and_a_path(self, location: str) -> None:
        with pytest.raises(ValueError, match="needs a bucket and a path"):
            File(location, format="csv")

    def test_a_filesystem_is_only_for_a_stored_file(self, tmp_path: Path) -> None:
        local = pafs.LocalFileSystem()

        with pytest.raises(ValueError, match="filesystem= is for a store's URI only"):
            File(tmp_path / "a.csv", filesystem=local)
        with pytest.raises(TypeError, match=r"pyarrow\.fs\.FileSystem"):
            File("s3://bucket/a.csv", filesystem="local")  # type: ignore[arg-type]

    def test_the_name_defaults_to_the_file_name(self, tmp_path: Path) -> None:
        assert File(tmp_path / "orders.csv").name == "orders.csv"
        assert File(tmp_path / "orders.csv", name="orders").name == "orders"

    def test_an_empty_name_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            File("orders.csv", name="")

    @pytest.mark.parametrize(
        ("location", "options"),
        [
            ("orders.csv.gz", {}),
            ("orders.csv.gz", {"format": "csv"}),
            ("orders.csv.bz2", {"format": "csv"}),
            ("https://example.org/orders.csv.gz?version=7", {"format": "csv"}),
        ],
        ids=["gz", "gz as csv", "bz2", "url"],
    )
    def test_compressed_files_are_rejected_when_created(
        self, location: str, options: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError, match="unsupported compression"):
            File(location, **options)

    @pytest.mark.parametrize("name", ["orders.csv.gz", "orders.csv.zst"])
    def test_a_custom_reader_gets_compressed_bytes_as_they_are(
        self, tmp_path: Path, name: str
    ) -> None:
        path = write(tmp_path / name, GZIPPED_CSV)

        snapshot = File(path, format=GzipCsv()).snapshot()

        assert snapshot.table.to_pylist() == [{"id": 1}, {"id": 2}]
        assert snapshot.info.fingerprint == hashlib.sha256(GZIPPED_CSV).hexdigest()

    @pytest.mark.parametrize("name", ["orders.csv", "orders.parquet"])
    def test_gzip_content_is_rejected_whatever_the_name(
        self, tmp_path: Path, name: str
    ) -> None:
        path = write(tmp_path / name, gzip.compress(b"code\nA\n"))

        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        error = failure.value
        assert str(error) == "the file is gzip-compressed, which is not supported yet"
        assert (error.error_type, error.helps) == (
            ErrorType.NOT_SUPPORTED,
            "Decompress it first.",
        )

    def test_csv_columns_are_text_exactly_as_written(self, tmp_path: Path) -> None:
        dataset = File(
            write(tmp_path / "orders.csv", "code,quantity,note\n01234,5,NA\n")
        )

        table = dataset.snapshot().table

        assert table.schema == pa.schema(
            [("code", pa.string()), ("quantity", pa.string()), ("note", pa.string())]
        )
        assert table.to_pylist() == [{"code": "01234", "quantity": "5", "note": "NA"}]

    def test_only_an_empty_field_is_missing_by_default(self, tmp_path: Path) -> None:
        dataset = File(write(tmp_path / "orders.csv", 'a,b,c\n,"",NA\n'))

        assert rows(dataset) == [{"a": None, "b": None, "c": "NA"}]

    def test_text_that_marks_a_missing_value_is_read_as_it_is(
        self, tmp_path: Path
    ) -> None:
        # What marks a missing value is the suite's missing=, for every source.
        path = write(tmp_path / "orders.csv", "a,b,c\nNA,-,x\n")

        assert rows(File(path, format=Csv())) == [{"a": "NA", "b": "-", "c": "x"}]

    def test_declared_columns_are_parsed_as_their_type(self, tmp_path: Path) -> None:
        path = write(
            tmp_path / "orders.csv",
            "code,quantity,shipped,paid\n01234,5,2026-10-17,true\n00501,,,false\n",
        )
        schema: dict[str, pa.DataType] = {
            "quantity": pa.int64(),
            "shipped": pa.date32(),
            "paid": pa.bool_(),
        }

        snapshot = File(path, format=Csv(schema=schema)).snapshot()
        table = typed(snapshot)

        # The file is read as text; a run reads the declared types.
        assert snapshot.table.schema == pa.schema(
            [(name, pa.string()) for name in ("code", *schema)]
        )
        assert snapshot.schema == pa.schema([("code", pa.string()), *schema.items()])
        assert table.to_pylist() == [
            {
                "code": "01234",
                "quantity": 5,
                "shipped": date(2026, 10, 17),
                "paid": True,
            },
            {"code": "00501", "quantity": None, "shipped": None, "paid": False},
        ]

    def test_a_value_its_type_cannot_hold_is_kept_as_written(
        self, tmp_path: Path
    ) -> None:
        path = write(tmp_path / "orders.csv", "code,quantity\nA,5\nB,12A\n")

        snapshot = File(path, format=Csv(schema={"quantity": pa.int64()})).snapshot()

        assert snapshot.declared["quantity"].type == pa.int64()
        assert snapshot.table.column("quantity").to_pylist() == ["5", "12A"]
        assert typed(snapshot).column("quantity").to_pylist() == [5, None]

    def test_a_declared_column_the_file_lacks_is_read_without_it(
        self, tmp_path: Path
    ) -> None:
        path = write(tmp_path / "orders.csv", "code,quantity\nA,5\n")

        snapshot = File(path, format=Csv(schema={"Quantity": pa.int64()})).snapshot()

        # The type applies to no column; an expected schema, or a check on
        # the column, says that it is missing.
        assert snapshot.table.column_names == ["code", "quantity"]
        assert "Quantity" not in snapshot.declared

    def test_another_delimiter(self, tmp_path: Path) -> None:
        path = write(tmp_path / "orders.csv", "code;quantity\nA;5\n")

        assert rows(File(path, format=Csv(delimiter=";"))) == [
            {"code": "A", "quantity": "5"}
        ]

    def test_quoted_fields_keep_delimiters_and_newlines(self, tmp_path: Path) -> None:
        path = write(tmp_path / "orders.csv", 'address,note\n"1 King St, #2","a\nb"\n')

        assert rows(File(path)) == [{"address": "1 King St, #2", "note": "a\nb"}]

    def test_a_byte_order_mark_is_not_part_of_the_first_name(
        self, tmp_path: Path
    ) -> None:
        path = write(tmp_path / "orders.csv", b"\xef\xbb\xbfcode\nA\n")

        assert rows(File(path)) == [{"code": "A"}]

    def test_a_header_without_rows_is_an_empty_table(self, tmp_path: Path) -> None:
        table = File(write(tmp_path / "orders.csv", "code,quantity\n")).snapshot().table

        assert table.num_rows == 0
        assert table.schema.names == ["code", "quantity"]

    @pytest.mark.parametrize("text", ["", "\ufeff", "\n\n"])
    def test_a_file_without_a_header_fails(self, tmp_path: Path, text: str) -> None:
        with pytest.raises(SourceError) as failure:
            File(write(tmp_path / "orders.csv", text)).snapshot()

        assert str(failure.value) == "could not read the CSV: it has no header row"
        assert failure.value.error_type == ErrorType.INVALID_DATA

    def test_parquet_keeps_its_own_types(self, tmp_path: Path) -> None:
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

    def test_a_file_that_is_not_parquet_fails(self, tmp_path: Path) -> None:
        path = write(tmp_path / "orders.parquet", "order_id\n7\n")

        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        # Arrow's own message names the temporary copy's path.
        assert str(failure.value) == "the file is not valid Parquet (ArrowInvalid)"
        assert failure.value.error_type == ErrorType.INVALID_DATA

    def test_a_parquet_file_cut_short_fails(self, tmp_path: Path) -> None:
        whole = parquet_bytes(pa.table({"id": list(range(1000))}))
        path = write(tmp_path / "orders.parquet", whole[: len(whole) // 2] + whole[-8:])

        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        assert str(failure.value) == "the file is not valid Parquet (OSError)"
        assert failure.value.error_type == ErrorType.INVALID_DATA

    def test_the_snapshot_records_path_modification_time_and_fingerprint(
        self,
        tmp_path: Path,
    ) -> None:
        content = b"code\n01234\n"
        path = write(tmp_path / "orders.csv", content)

        info = File(path).snapshot().info

        assert info.name == str(path)
        assert info.modified_at == MODIFIED
        assert info.fingerprint == hashlib.sha256(content).hexdigest()
        assert info.files == (
            SourceFile(
                str(path), len(content), MODIFIED, hashlib.sha256(content).hexdigest()
            ),
        )
        assert info.kind is SourceKind.FILE
        assert info.fingerprint_kind is FingerprintKind.SHA256
        assert info.fingerprint_covers is FingerprintCovers.FILE
        assert info.consistency is Consistency.COPY
        assert info.data_as_of is not None
        assert info.taken_at is not None
        assert info.data_as_of <= info.taken_at

    def test_an_archive_is_fingerprinted_by_the_member_read(
        self, tmp_path: Path
    ) -> None:
        first = archive_bytes({"orders.csv": CSV}, datetime(2026, 11, 30, 5, 9))
        again = archive_bytes({"orders.csv": CSV}, datetime(2026, 12, 1, 5, 11))
        assert first != again

        infos = [
            File(write(tmp_path / name, body)).snapshot().info
            for name, body in (("first.zip", first), ("again.zip", again))
        ]

        assert [info.fingerprint for info in infos] == [
            hashlib.sha256(CSV).hexdigest()
        ] * 2
        assert [info.files[0].sha256 for info in infos] == [
            hashlib.sha256(first).hexdigest(),
            hashlib.sha256(again).hexdigest(),
        ]

    @pytest.mark.parametrize("remote", [False, True], ids=["local", "http"])
    def test_the_copy_time_precedes_parsing(
        self, tmp_path: Path, web_server: LocalWebServer, remote: bool
    ) -> None:
        parsing: list[datetime] = []

        class ObservingCsv:
            def read(self, path: Path) -> ReadResult:
                parsing.append(datetime.now(UTC))
                return Csv().read(path)

        path = write(tmp_path / "orders.csv", CSV)
        location = web_server.serve("/orders.csv", Response(CSV)) if remote else path
        before = datetime.now(UTC)
        info = File(location, format=ObservingCsv()).snapshot().info

        assert info.data_as_of is not None
        assert info.taken_at is not None
        assert before <= info.data_as_of <= parsing[0] <= info.taken_at
        assert info.fingerprint == hashlib.sha256(CSV).hexdigest()

    def test_a_relative_path_is_recorded_as_absolute(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write(tmp_path / "orders.csv", "code\nA\n")
        monkeypatch.chdir(tmp_path)

        assert File("orders.csv").snapshot().info.name == str(tmp_path / "orders.csv")

    @pytest.mark.parametrize(
        "content", ["code\nA\n", ""], ids=["after a snapshot", "after a failure"]
    )
    def test_the_temporary_copy_is_removed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
    ) -> None:
        scratch = tmp_path / "scratch"
        scratch.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(scratch))
        dataset = File(write(tmp_path / "orders.csv", content))

        with contextlib.suppress(SourceError):
            dataset.snapshot()

        assert list(scratch.iterdir()) == []

    def test_a_missing_file_fails_naming_it(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.csv"

        with pytest.raises(DatasetNotFoundError) as missing:
            File(path).snapshot()

        assert str(missing.value) == f"no file {path}"

    def test_a_directory_fails(self, tmp_path: Path) -> None:
        (tmp_path / "orders.csv").mkdir()

        with pytest.raises(SourceError, match="Is a directory"):
            File(tmp_path / "orders.csv").snapshot()

    def test_a_file_that_changes_while_it_is_read_fails(self, tmp_path: Path) -> None:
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
                "quollara.sources._fetch._stat",
                autospec=True,
                side_effect=stat_then_append,
            ),
            pytest.raises(SourceError) as failure,
        ):
            File(path).snapshot()

        error = failure.value
        assert str(error) == f"{path}: the file changed while it was read"
        assert (error.error_type, error.helps) == (
            ErrorType.UNAVAILABLE,
            "Run again once it is complete.",
        )

    def test_a_csv_url_is_downloaded_and_parsed(
        self, web_server: LocalWebServer
    ) -> None:
        url = web_server.serve("/exports/orders.csv", Response(CSV))

        dataset = File(url, format=Csv(schema={"quantity": pa.int64()}))

        assert typed(dataset.snapshot()).to_pylist() == [
            {"code": "01234", "quantity": 5}
        ]

    def test_a_parquet_url_is_downloaded_and_parsed(
        self, web_server: LocalWebServer
    ) -> None:
        written = pa.table({"quantity": pa.array([5, None], pa.int32())})
        url = web_server.serve("/orders.parquet", Response(parquet_bytes(written)))

        assert File(url).snapshot().table.equals(written)

    def test_the_snapshot_records_url_last_modified_and_fingerprint(
        self,
        web_server: LocalWebServer,
    ) -> None:
        headers = {"Last-Modified": LAST_MODIFIED}
        url = web_server.serve("/orders.csv", Response(CSV, headers=headers))

        info = File(url).snapshot().info

        assert info.name == url
        assert info.modified_at == datetime(2026, 10, 17, 6, 11, 21, tzinfo=UTC)
        assert info.fingerprint == hashlib.sha256(CSV).hexdigest()
        assert info.kind is SourceKind.FILE
        assert info.fingerprint_kind is FingerprintKind.SHA256
        assert info.fingerprint_covers is FingerprintCovers.FILE
        assert info.consistency is Consistency.COPY

    @pytest.mark.parametrize(
        "headers", [{}, {"Last-Modified": "yesterday"}], ids=["absent", "unreadable"]
    )
    def test_an_unknown_modification_time_is_left_empty(
        self, web_server: LocalWebServer, headers: dict[str, str]
    ) -> None:
        url = web_server.serve("/orders.csv", Response(CSV, headers=headers))

        assert File(url).snapshot().info.modified_at is None

    def test_name_and_format_come_from_the_url_path_without_its_query(
        self,
        web_server: LocalWebServer,
    ) -> None:
        url = web_server.serve("/exports/orders%202026.csv", Response(CSV))

        dataset = File(f"{url}?version=7")

        assert dataset.name == "orders 2026.csv"
        assert dataset.snapshot().table.num_rows == 1

    def test_each_snapshot_downloads_the_file_as_it_is_then(
        self,
        web_server: LocalWebServer,
    ) -> None:
        url = web_server.serve("/orders.csv", Response(CSV))
        dataset = File(url)
        first = dataset.snapshot()

        web_server.serve("/orders.csv", Response(CSV + b"00501,7\n"))

        assert first.table.num_rows == 1
        assert dataset.snapshot().table.num_rows == 2
        assert web_server.requests == ["/orders.csv", "/orders.csv"]

    def test_redirects_are_followed_and_the_requested_url_is_recorded(
        self,
        web_server: LocalWebServer,
    ) -> None:
        moved = web_server.serve("/v2/orders.csv", Response(CSV))
        url = web_server.serve(
            "/orders.csv", Response(status=302, headers={"Location": moved})
        )

        snapshot = File(url).snapshot()

        assert snapshot.table.num_rows == 1
        assert snapshot.info.name == url

    @pytest.mark.parametrize(
        ("status", "reason", "error_type"),
        [
            (401, "Unauthorized", ErrorType.PERMISSION_DENIED),
            (403, "Forbidden", ErrorType.PERMISSION_DENIED),
            (407, "Proxy Authentication Required", ErrorType.PERMISSION_DENIED),
            (404, "Not Found", ErrorType.NOT_FOUND),
            (410, "Gone", ErrorType.NOT_FOUND),
            (408, "Request Timeout", ErrorType.TIMED_OUT),
            (504, "Gateway Timeout", ErrorType.TIMED_OUT),
            (429, "Too Many Requests", ErrorType.LIMIT_EXCEEDED),
            (500, "Internal Server Error", ErrorType.UNAVAILABLE),
            (502, "Bad Gateway", ErrorType.UNAVAILABLE),
            (503, "Service Unavailable", ErrorType.UNAVAILABLE),
            (400, "Bad Request", ErrorType.UNKNOWN),
            (501, "Not Implemented", ErrorType.UNKNOWN),
        ],
    )
    def test_an_http_error_is_typed_by_its_status(
        self,
        web_server: LocalWebServer,
        status: int,
        reason: str,
        error_type: ErrorType,
    ) -> None:
        url = web_server.serve("/orders.csv", Response(b"no", status=status))

        with pytest.raises(SourceError) as failure:
            File(url).snapshot()

        error = failure.value
        shown = f"{url}: HTTP {status} {reason}"
        if status in (404, 410):
            # Not there: the file itself is missing, which a delivery tells
            # from a file it cannot read.
            assert isinstance(error, DatasetNotFoundError)
            shown = f"no file {url} (HTTP {status})"
        assert str(error) == shown
        assert (error.error_type, error.details) == (
            error_type,
            {"http_status": status},
        )

    def test_a_download_cut_short_fails(self, web_server: LocalWebServer) -> None:
        url = web_server.serve("/orders.csv", Response(CSV, cut_after=10))

        with pytest.raises(
            SourceError,
            match=f"download incomplete: {len(CSV)} bytes expected, 10 received",
        ) as failure:
            File(url).snapshot()

        assert failure.value.error_type == ErrorType.UNAVAILABLE

    def test_a_download_without_its_length_is_read(
        self, web_server: LocalWebServer
    ) -> None:
        url = web_server.serve("/orders.csv", Response(CSV, chunked=True))

        assert File(url).snapshot().table.num_rows == 1

    def test_a_download_without_its_length_cut_short_fails(
        self, web_server: LocalWebServer
    ) -> None:
        response = Response(CSV, chunked=True, cut_after=10)
        url = web_server.serve("/orders.csv", response)

        with pytest.raises(SourceError) as failure:
            File(url).snapshot()

        assert str(failure.value) == f"{url}: could not download (RemoteProtocolError)"
        assert failure.value.error_type == ErrorType.UNAVAILABLE

    def test_an_unreachable_server_fails(self, web_server: LocalWebServer) -> None:
        url = web_server.url("/orders.csv")
        web_server.close()

        with pytest.raises(SourceError) as failure:
            File(url).snapshot()

        # httpx's own message carries the operating system's words.
        assert str(failure.value) == f"{url}: could not download (ConnectError)"
        assert failure.value.error_type == ErrorType.UNAVAILABLE

    def test_a_download_that_takes_too_long_fails(self) -> None:
        url = "http://127.0.0.1:9/orders.csv"

        with (
            patch(
                "quollara.sources._fetch.httpx.stream",
                autospec=True,
                side_effect=httpx.ReadTimeout("The read operation timed out"),
            ),
            pytest.raises(SourceError) as failure,
        ):
            File(url).snapshot()

        assert str(failure.value) == f"{url}: could not download (ReadTimeout)"
        assert failure.value.error_type == ErrorType.TIMED_OUT

    def test_another_download_failure_is_named_by_its_class(
        self, web_server: LocalWebServer
    ) -> None:
        url = web_server.url("/orders.csv")
        web_server.serve("/orders.csv", Response(status=302, headers={"Location": url}))

        with pytest.raises(SourceError) as failure:
            File(url).snapshot()

        assert str(failure.value) == f"{url}: could not download (TooManyRedirects)"
        assert failure.value.error_type == ErrorType.UNKNOWN

    def test_a_password_in_the_url_is_never_recorded(
        self, web_server: LocalWebServer
    ) -> None:
        served = web_server.serve("/orders.csv", Response(CSV))
        url = served.replace("http://", "http://reader:s3cret@")
        dataset = File(url)

        info = dataset.snapshot().info

        assert info.name == served.replace("http://", "http://reader:***@")
        assert "s3cret" not in repr(dataset)

    def test_a_query_such_as_a_signature_is_never_recorded(
        self, web_server: LocalWebServer
    ) -> None:
        served = web_server.serve("/orders.csv", Response(CSV))
        dataset = File(f"{served}?X-Amz-Signature=s3cret#part")

        info = dataset.snapshot().info
        looked = dataset.look()

        assert info.name == served
        assert looked.looked_in == served
        assert "s3cret" not in repr(dataset)

    def test_a_password_never_appears_in_errors(
        self, web_server: LocalWebServer
    ) -> None:
        url = web_server.url("/missing.csv").replace("http://", "http://reader:s3cret@")

        with pytest.raises(SourceError) as excinfo:
            File(url).snapshot()

        assert "s3cret" not in str(excinfo.value)
        assert "reader:***@" in str(excinfo.value)

    @pytest.mark.parametrize("encoding", ["cp1252", "utf-16", "utf-8"])
    def test_explicit_csv_encoding_applies_to_headers_and_values(
        self, tmp_path: Path, encoding: str
    ) -> None:
        path = tmp_path / "orders.csv"
        path.write_bytes("numéro;name;qty\n001;café;2\n".encode(encoding))

        snapshot = File(
            path,
            format=Csv(encoding=encoding, delimiter=";", schema={"qty": pa.int64()}),
        ).snapshot()

        assert typed(snapshot).to_pylist() == [
            {"numéro": "001", "name": "café", "qty": 2}
        ]
        assert snapshot.info.details["encoding"] == encoding

    @pytest.mark.parametrize(
        ("body", "where"),
        [
            (b"name\ncaf\xe9\n", "column 'name'"),
            (b"nam\xffe\n1\n", "the file"),
        ],
    )
    def test_utf8_does_not_replace_invalid_bytes(
        self, tmp_path: Path, body: bytes, where: str
    ) -> None:
        path = tmp_path / "orders.csv"
        path.write_bytes(body)
        with pytest.raises(SourceError) as failure:
            File(path).snapshot()

        error = failure.value
        assert str(error) == f"{where} is not valid utf-8"
        assert (error.error_type, error.helps) == (
            ErrorType.INVALID_DATA,
            "If the file is in another encoding, give it with encoding=.",
        )

    def test_a_csv_format_reads_a_file_named_otherwise(self, tmp_path: Path) -> None:
        path = write(tmp_path / "orders.parquet", "id\n1\n")

        assert rows(File(path, format=Csv(encoding="cp1252"))) == [{"id": "1"}]

    def test_explicit_encoding_never_replaces_undecodable_bytes(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.csv"
        path.write_bytes(b"id\n\x81\n")

        with pytest.raises(SourceError) as failure:
            File(path, format=Csv(encoding="cp1252")).snapshot()

        assert str(failure.value) == "the file is not valid cp1252"
        assert failure.value.error_type == ErrorType.INVALID_DATA


class TestFileLook:
    def test_finds_a_local_file_with_its_size_and_time_without_reading_it(
        self, tmp_path: Path
    ) -> None:
        path = write(tmp_path / "orders.csv", CSV)

        looked = File(path).look()

        assert looked.there
        assert looked.found == (SourceFile(str(path), len(CSV), MODIFIED),)

    def test_a_missing_local_file_is_not_there(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.csv"

        looked = File(path).look()

        assert not looked.there
        assert looked.missing == f"no file {path}"

    def test_a_folder_is_not_a_file(self, tmp_path: Path) -> None:
        (tmp_path / "orders.csv").mkdir()

        looked = File(tmp_path / "orders.csv").look()

        assert looked.missing == f"{tmp_path / 'orders.csv'} is not a file"

    def test_looks_at_a_url_with_head_only(self, web_server: LocalWebServer) -> None:
        url = web_server.serve(
            "/orders.csv", Response(CSV, headers={"Last-Modified": LAST_MODIFIED})
        )

        looked = File(url).look()

        assert looked.found == (SourceFile(url, len(CSV), MODIFIED),)
        assert web_server.requests == ["HEAD /orders.csv"]

    @pytest.mark.parametrize("status", [404, 410])
    def test_a_url_answering_not_found_or_gone_is_not_there(
        self, web_server: LocalWebServer, status: int
    ) -> None:
        url = web_server.serve("/orders.csv", Response(b"", status=status))

        assert File(url).look().missing == f"no file {url} (HTTP {status})"

    @pytest.mark.parametrize("status", [405, 501])
    def test_a_server_without_head_is_asked_with_get_for_the_headers(
        self, web_server: LocalWebServer, status: int
    ) -> None:
        url = web_server.serve(
            "/orders.csv",
            Response(CSV, headers={"Last-Modified": LAST_MODIFIED}, head_status=status),
        )

        looked = File(url).look()

        assert looked.found == (SourceFile(url, len(CSV), MODIFIED),)
        assert web_server.requests == ["HEAD /orders.csv", "/orders.csv"]

    @pytest.mark.parametrize("status", [404, 410])
    def test_a_server_without_head_can_say_the_file_is_not_there(
        self, web_server: LocalWebServer, status: int
    ) -> None:
        url = web_server.serve(
            "/orders.csv", Response(b"", status=status, head_status=405)
        )

        assert File(url).look().missing == f"no file {url} (HTTP {status})"

    def test_a_server_that_answers_neither_head_nor_get_is_an_error(
        self, web_server: LocalWebServer
    ) -> None:
        url = web_server.serve("/orders.csv", Response(b"", status=405))

        with pytest.raises(SourceError, match="HTTP 405"):
            File(url).look()

    def test_a_refusal_to_look_is_an_error(self, web_server: LocalWebServer) -> None:
        url = web_server.serve("/orders.csv", Response(b"", status=403))

        with pytest.raises(SourceError) as refused:
            File(url).look()

        assert refused.value.error_type is ErrorType.PERMISSION_DENIED

    def test_says_it_holds_a_file(self, tmp_path: Path) -> None:
        assert File(tmp_path / "a.csv").delivery_kind == "file"


def put(s3: LocalS3, bucket: str, key: str, body: bytes) -> str:
    with s3.filesystem.open_output_stream(f"{bucket}/{key}") as stream:
        stream.write(body)
    return f"s3://{bucket}/{key}"


@pytest.mark.s3
class TestStoredFile:
    def test_creating_a_stored_file_connects_to_nothing(self) -> None:
        # No server, no credentials: nothing is reached until it is read.
        dataset = File("s3://no-such-bucket/prices.csv")

        assert dataset.name == "prices.csv"
        assert dataset.delivery_kind == "file"
        assert "s3://no-such-bucket/prices.csv" in repr(dataset)

    def test_reads_a_file_in_s3_with_the_platforms_credentials(
        self, s3: LocalS3
    ) -> None:
        uri = put(s3, s3.new_bucket(), "landing/prices.csv", CSV)

        snapshot = File(uri).snapshot()

        assert snapshot.table.to_pylist() == [{"code": "01234", "quantity": "5"}]
        assert snapshot.info.name == uri
        assert snapshot.info.fingerprint == hashlib.sha256(CSV).hexdigest()
        assert snapshot.info.modified_at is not None
        assert snapshot.info.modified_at.tzinfo is not None

    def test_reads_through_a_filesystem_the_caller_configured(
        self, s3_server: LocalS3
    ) -> None:
        # No environment points s3:// at the server: only the filesystem does.
        uri = put(s3_server, s3_server.new_bucket(), "prices.csv", CSV)

        dataset = File(uri, filesystem=s3_server.filesystem)

        assert rows(dataset) == [{"code": "01234", "quantity": "5"}]
        assert dataset.look().found[0].size == len(CSV)

    def test_looks_without_reading(self, s3: LocalS3) -> None:
        bucket = s3.new_bucket()
        uri = put(s3, bucket, "prices.csv", CSV)

        found = File(uri).look()
        missing = File(f"s3://{bucket}/other.csv").look()

        assert [(f.location, f.size) for f in found.found] == [(uri, len(CSV))]
        assert missing.missing == f"no file s3://{bucket}/other.csv"

    def test_a_stored_file_not_there_is_told_apart(self, s3: LocalS3) -> None:
        uri = f"s3://{s3.new_bucket()}/prices.csv"

        with pytest.raises(DatasetNotFoundError, match=f"no file {uri}"):
            File(uri).snapshot()

    def test_a_folder_is_not_a_file(self, s3: LocalS3) -> None:
        bucket = s3.new_bucket()
        put(s3, bucket, "day/prices.csv", CSV)

        assert File(f"s3://{bucket}/day", format="csv").look().missing == (
            f"s3://{bucket}/day is not a file"
        )

    def test_a_store_that_cannot_be_reached_is_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unreachable = pafs.S3FileSystem(
            access_key="k",
            secret_key="s",
            region="us-east-1",
            scheme="http",
            endpoint_override="127.0.0.1:9",
            connect_timeout=0.2,
            request_timeout=0.2,
            retry_strategy=pafs.AwsStandardS3RetryStrategy(max_attempts=1),
        )

        with pytest.raises(SourceError) as failure:
            File("s3://bucket/prices.csv", filesystem=unreachable).look()

        assert failure.value.error_type is ErrorType.UNAVAILABLE
        assert str(failure.value) == (
            "s3://bucket/prices.csv: could not look (OSError)"
        )

    def test_a_delivery_in_s3_is_decided_before_it_is_read(self, s3: LocalS3) -> None:
        bucket = s3.new_bucket()
        suite = qa.Suite(
            "prices",
            dataset=File(f"s3://{bucket}/prices_20261112.csv"),
            delivery=qa.Delivery(availability=qa.delivery.File()),
            checks=[qa.rules.NotNull("code")],
        )

        before = qa.run(suite, runtime=PolarsRuntime())
        put(s3, bucket, "prices_20261112.csv", CSV)
        after = qa.run(suite, runtime=PolarsRuntime())

        assert before.status is qa.Status.FAILED
        assert before.delivery is not None
        assert before.delivery.availability.message == (
            f"no file s3://{bucket}/prices_20261112.csv"
        )
        assert after.status is qa.Status.PASSED
