import gc
import os
from datetime import UTC, date, datetime
from pathlib import Path

import paramiko  # type: ignore[import-untyped]
import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq
import pytest
from support.sftp import Connections, LocalSftp

import quollara as qa
from quollara.core.errors import ErrorType, SourceError
from quollara.layouts import Hive
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import File, Folder
from quollara.sources.stores import Sftp, sftp_filesystem

pytestmark = pytest.mark.sftp

WRITTEN = datetime(2026, 11, 12, 5, 41, 9, tzinfo=UTC)
KEY = paramiko.RSAKey.generate(1024)


def server(tmp_path: Path) -> LocalSftp:
    """An SFTP client over a folder holding a price file and two days."""
    (tmp_path / "outbound").mkdir()
    prices = tmp_path / "outbound" / "prices.csv"
    prices.write_text("isin,price\nXS1,1.5\n")
    os.utime(prices, (WRITTEN.timestamp(), WRITTEN.timestamp()))
    for day in ("2026-11-11", "2026-11-12"):
        folder = tmp_path / "holdings" / f"file_date={day}"
        folder.mkdir(parents=True)
        pq.write_table(pa.table({"account_id": ["A1"]}), folder / "part-0.parquet")
    return LocalSftp(tmp_path)


class TestSftp:
    @pytest.mark.parametrize(
        ("uri", "message"),
        [
            ("sftp:///outbound/a.csv", "needs a host and a path"),
            ("sftp://host", "needs a host and a path"),
            ("sftp://vendor:secret@host/a.csv", "must not hold a password"),
        ],
    )
    def test_refuses_a_location_it_cannot_use(self, uri: str, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            File(uri)

    def test_a_path_is_from_the_servers_root(self) -> None:
        assert (
            Sftp().path("sftp://vendor@host:2222/out%20box/a.csv") == "/out box/a.csv"
        )

    def test_reaching_a_server_connects_only_when_used(self) -> None:
        filesystem, path = Sftp().reach("sftp://no-such-host.invalid/outbound/a.csv")

        assert isinstance(filesystem, pafs.PyFileSystem)
        assert path == "/outbound/a.csv"


class TestSftpFilesystem:
    def test_a_file_is_read_through_one_connection(self, tmp_path: Path) -> None:
        connect = Connections(server(tmp_path))
        dataset = File(
            "sftp://vendor@host/outbound/prices.csv",
            filesystem=sftp_filesystem(connect),
        )

        snapshot = dataset.snapshot()

        assert snapshot.table.to_pylist() == [{"isin": "XS1", "price": "1.5"}]
        assert snapshot.info.name == "sftp://vendor@host/outbound/prices.csv"
        assert snapshot.info.modified_at == WRITTEN
        assert connect.made == 1

    def test_a_delivery_on_a_server_is_decided_like_any_other(
        self, tmp_path: Path
    ) -> None:
        filesystem = sftp_filesystem(Connections(server(tmp_path)))
        holdings = Folder(
            "sftp://host/holdings/",
            format="parquet",
            layout=Hive(file_date=pa.date32()),
            filesystem=filesystem,
        )

        def run(day: date) -> qa.RunResult:
            return qa.run(
                qa.Suite(
                    "holdings",
                    dataset=holdings,
                    delivery=qa.Delivery(
                        availability=qa.delivery.FilePartition(file_date=day)
                    ),
                    checks=[qa.rules.NotNull("account_id")],
                ),
                runtime=PolarsRuntime(),
            )

        there, missing = run(date(2026, 11, 12)), run(date(2026, 11, 13))

        assert there.status is qa.Status.PASSED
        assert there.delivery is not None
        assert there.source is not None
        assert [f.location for f in there.source.files] == [
            "sftp://host/holdings/file_date=2026-11-12/part-0.parquet"
        ]
        assert missing.delivery is not None
        assert missing.delivery.availability.message == (
            "no folder sftp://host/holdings/file_date=2026-11-13/"
        )

    def test_a_missing_file_is_not_there(self, tmp_path: Path) -> None:
        dataset = File(
            "sftp://host/outbound/missing.csv",
            filesystem=sftp_filesystem(Connections(server(tmp_path))),
        )

        assert dataset.look().missing == "no file sftp://host/outbound/missing.csv"

    def test_the_connection_is_closed_once_unused(self, tmp_path: Path) -> None:
        client = server(tmp_path)
        filesystem = sftp_filesystem(Connections(client))
        filesystem.get_file_info("/outbound/prices.csv")

        del filesystem
        gc.collect()

        assert client.closed

    def test_never_writes(self, tmp_path: Path) -> None:
        filesystem = sftp_filesystem(Connections(server(tmp_path)))

        with pytest.raises(PermissionError, match="read only"):
            filesystem.delete_file("/outbound/prices.csv")
        with pytest.raises(PermissionError, match="read only"):
            filesystem.open_output_stream("/outbound/new.csv")

    @pytest.mark.parametrize(
        ("failure", "error_type", "message"),
        [
            (
                paramiko.AuthenticationException("no"),
                ErrorType.PERMISSION_DENIED,
                "SSH authentication failed",
            ),
            (
                paramiko.SSHException("Server 'host' not found in known_hosts"),
                ErrorType.PERMISSION_DENIED,
                "the server's host key is not in known_hosts",
            ),
            (
                paramiko.BadHostKeyException("host", KEY, KEY),
                ErrorType.PERMISSION_DENIED,
                "the server's host key is not the one in known_hosts",
            ),
            (
                paramiko.SSHException("Error reading SSH protocol banner"),
                ErrorType.UNAVAILABLE,
                "could not look (ConnectionError)",
            ),
            (ConnectionRefusedError(111, "refused"), ErrorType.UNAVAILABLE, None),
        ],
    )
    def test_a_failure_to_connect_is_typed(
        self,
        tmp_path: Path,
        failure: BaseException,
        error_type: ErrorType,
        message: str | None,
    ) -> None:
        dataset = File(
            "sftp://host/outbound/prices.csv",
            filesystem=sftp_filesystem(Connections(failure)),
        )

        with pytest.raises(SourceError) as failed:
            dataset.look()

        assert failed.value.error_type is error_type
        if message is not None:
            assert message in str(failed.value)

    def test_connect_must_be_callable(self) -> None:
        with pytest.raises(TypeError, match=r"connected paramiko\.SFTPClient"):
            sftp_filesystem("sftp://host")  # type: ignore[arg-type]
