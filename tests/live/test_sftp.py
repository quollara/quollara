"""Files on a real SFTP server: the platform's SSH setup, host keys, delivery.

Set QUOLLARA_SFTP_SERVER (``user@host:port``, such as
``quollara@127.0.0.1:2222``), QUOLLARA_SFTP_KEY (a private key the server
accepts) and QUOLLARA_SFTP_KNOWN_HOSTS (a known_hosts file with the server's
key), and a writable home folder for the user.
"""

import os
import shutil
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import paramiko  # type: ignore[import-untyped]
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import quollara as qa
from quollara.core.errors import ErrorType, SourceError
from quollara.layouts import Hive
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import File, Folder
from quollara.sources.stores import sftp_filesystem

pytestmark = pytest.mark.sftp


@dataclass(frozen=True)
class Server:
    user: str
    host: str
    port: int
    key: Path
    known_hosts: Path
    folder: str

    def uri(self, path: str) -> str:
        return f"sftp://{self.user}@{self.host}:{self.port}{self.folder}/{path}"

    def connect(self) -> paramiko.SFTPClient:
        client = paramiko.SSHClient()
        client.load_host_keys(str(self.known_hosts))
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        client.connect(
            self.host,
            port=self.port,
            username=self.user,
            key_filename=str(self.key),
            allow_agent=False,
            look_for_keys=False,
        )
        return client.open_sftp()


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Server]:
    """The server, with a folder of test files that is removed afterwards."""
    given = os.environ.get("QUOLLARA_SFTP_SERVER")
    if not given:
        pytest.skip("set QUOLLARA_SFTP_SERVER for live SFTP tests")
    user, _, place = given.partition("@")
    host, _, port = place.partition(":")
    local = tmp_path_factory.mktemp("upload")
    (local / "prices.csv").write_text("isin,price\nXS1,1.5\n")
    pq.write_table(pa.table({"account_id": ["A1"]}), local / "part-0.parquet")
    probe = Server(
        user,
        host,
        int(port or 22),
        Path(os.environ["QUOLLARA_SFTP_KEY"]),
        Path(os.environ["QUOLLARA_SFTP_KNOWN_HOSTS"]),
        "",
    )
    sftp = probe.connect()
    folder = f"{sftp.normalize('.')}/quollara-{uuid.uuid4().hex[:12]}"
    for made in (
        folder,
        f"{folder}/holdings",
        f"{folder}/holdings/file_date=2026-11-12",
    ):
        sftp.mkdir(made)
    sftp.put(str(local / "prices.csv"), f"{folder}/prices.csv")
    sftp.put(
        str(local / "part-0.parquet"),
        f"{folder}/holdings/file_date=2026-11-12/part-0.parquet",
    )
    try:
        yield Server(
            probe.user, probe.host, probe.port, probe.key, probe.known_hosts, folder
        )
    finally:
        sftp.remove(f"{folder}/holdings/file_date=2026-11-12/part-0.parquet")
        sftp.rmdir(f"{folder}/holdings/file_date=2026-11-12")
        sftp.rmdir(f"{folder}/holdings")
        sftp.remove(f"{folder}/prices.csv")
        sftp.rmdir(folder)
        sftp.get_channel().get_transport().close()


@pytest.fixture
def home(server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home folder whose ~/.ssh holds the key, as a workstation's would."""
    ssh = tmp_path / ".ssh"
    ssh.mkdir(mode=0o700)
    shutil.copy(server.key, ssh / "id_ed25519")
    (ssh / "id_ed25519").chmod(0o600)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    return ssh


class TestSftp:
    def test_reads_with_the_platforms_ssh_setup(
        self, server: Server, home: Path
    ) -> None:
        shutil.copy(server.known_hosts, home / "known_hosts")
        holdings = Folder(
            server.uri("holdings/"),
            format="parquet",
            layout=Hive(file_date=pa.date32()),
        )

        def delivered(day: date) -> qa.RunResult:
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

        prices = File(server.uri("prices.csv")).snapshot()
        there, missing = delivered(date(2026, 11, 12)), delivered(date(2026, 11, 13))

        assert prices.table.to_pylist() == [{"isin": "XS1", "price": "1.5"}]
        assert prices.info.modified_at is not None
        assert there.status is qa.Status.PASSED
        assert missing.delivery is not None
        assert missing.delivery.availability.message == (
            f"no folder {server.uri('holdings/file_date=2026-11-13/')}"
        )

    def test_a_server_whose_key_is_not_known_is_refused(
        self, server: Server, home: Path
    ) -> None:
        (home / "known_hosts").write_text("")

        with pytest.raises(SourceError) as refused:
            File(server.uri("prices.csv")).look()

        assert refused.value.error_type is ErrorType.PERMISSION_DENIED
        assert "host key is not in known_hosts" in str(refused.value)

    def test_reads_through_a_connection_the_caller_makes(self, server: Server) -> None:
        dataset = File(
            server.uri("prices.csv"), filesystem=sftp_filesystem(server.connect)
        )

        assert dataset.snapshot().table.num_rows == 1
