import hashlib
import re
from datetime import UTC, datetime

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.web import LocalWebServer, Response

from quollara.core.errors import SourceError
from quollara.sources import File

CSV = b"code,quantity\n01234,5\n"
LAST_MODIFIED = "Sat, 17 Oct 2026 06:11:21 GMT"


def parquet_bytes(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink)
    return sink.getvalue().to_pybytes()


def test_a_csv_url_is_downloaded_and_parsed(web_server: LocalWebServer) -> None:
    url = web_server.serve("/exports/orders.csv", Response(CSV))

    dataset = File(url, schema={"quantity": pa.int64()})

    assert dataset.snapshot().table.to_pylist() == [{"code": "01234", "quantity": 5}]


def test_a_parquet_url_is_downloaded_and_parsed(web_server: LocalWebServer) -> None:
    written = pa.table({"quantity": pa.array([5, None], pa.int32())})
    url = web_server.serve("/orders.parquet", Response(parquet_bytes(written)))

    assert File(url).snapshot().table.equals(written)


def test_the_snapshot_records_url_last_modified_and_fingerprint(
    web_server: LocalWebServer,
) -> None:
    headers = {"Last-Modified": LAST_MODIFIED}
    url = web_server.serve("/orders.csv", Response(CSV, headers=headers))

    info = File(url).snapshot().info

    assert info.source == url
    assert info.modified_at == datetime(2026, 10, 17, 6, 11, 21, tzinfo=UTC)
    assert info.sha256 == hashlib.sha256(CSV).hexdigest()


@pytest.mark.parametrize(
    "headers", [{}, {"Last-Modified": "yesterday"}], ids=["absent", "unreadable"]
)
def test_an_unknown_modification_time_is_left_empty(
    web_server: LocalWebServer, headers: dict[str, str]
) -> None:
    url = web_server.serve("/orders.csv", Response(CSV, headers=headers))

    assert File(url).snapshot().info.modified_at is None


def test_name_and_format_come_from_the_url_path_without_its_query(
    web_server: LocalWebServer,
) -> None:
    url = web_server.serve("/exports/orders%202026.csv", Response(CSV))

    dataset = File(f"{url}?version=7")

    assert dataset.name == "orders 2026.csv"
    assert dataset.snapshot().table.num_rows == 1


def test_each_snapshot_downloads_the_file_as_it_is_then(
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
    web_server: LocalWebServer,
) -> None:
    moved = web_server.serve("/v2/orders.csv", Response(CSV))
    url = web_server.serve(
        "/orders.csv", Response(status=302, headers={"Location": moved})
    )

    snapshot = File(url).snapshot()

    assert snapshot.table.num_rows == 1
    assert snapshot.info.source == url


def test_an_http_error_fails_naming_the_url_and_status(
    web_server: LocalWebServer,
) -> None:
    url = web_server.url("/missing.csv")

    with pytest.raises(SourceError, match=f"^{re.escape(url)}: HTTP 404 Not Found$"):
        File(url).snapshot()


def test_a_download_cut_short_fails(web_server: LocalWebServer) -> None:
    url = web_server.serve("/orders.csv", Response(CSV, cut_after=10))

    with pytest.raises(
        SourceError,
        match=f"download incomplete: {len(CSV)} bytes expected, 10 received",
    ):
        File(url).snapshot()


def test_an_unreachable_server_fails(web_server: LocalWebServer) -> None:
    url = web_server.url("/orders.csv")
    web_server.close()

    with pytest.raises(SourceError, match=f"{re.escape(url)}: could not download"):
        File(url).snapshot()


def test_a_password_in_the_url_is_never_recorded(web_server: LocalWebServer) -> None:
    served = web_server.serve("/orders.csv", Response(CSV))
    url = served.replace("http://", "http://reader:s3cret@")
    dataset = File(url)

    info = dataset.snapshot().info

    assert info.source == served.replace("http://", "http://reader:***@")
    assert "s3cret" not in repr(dataset)


def test_a_password_never_appears_in_errors(web_server: LocalWebServer) -> None:
    url = web_server.url("/missing.csv").replace("http://", "http://reader:s3cret@")

    with pytest.raises(SourceError) as excinfo:
        File(url).snapshot()

    assert "s3cret" not in str(excinfo.value)
    assert "reader:***@" in str(excinfo.value)
