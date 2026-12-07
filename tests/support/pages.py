"""The services that pages of the user guide run against, by name.

A page that holds ``<!-- service: NAME -->`` runs with that service started
and its settings in the environment, so its code connects as a reader's
would, and its outputs are real. Each service holds the data its page
describes.
"""

from __future__ import annotations

import contextlib
import io
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import paramiko  # type: ignore[import-untyped]
import pyarrow as pa
import pyarrow.parquet as pq
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from support.s3 import KeyCheckingS3
from support.ssh import LocalSshServer


@contextlib.contextmanager
def _s3() -> Iterator[dict[str, str]]:
    """Starts S3 with the landing bucket of the S3 page.

    Yields:
        The settings of the server: the ``AWS_*`` variables that Arrow's S3
        client reads, and the ``LANDING_*`` values that the page reads as a
        secret store would provide them.
    """
    server = KeyCheckingS3()
    try:
        holdings = pa.table(
            {
                "account_id": ["A-1", "A-2", None, "A-4"],
                "balance": [120.5, 80.0, 15.25, 300.0],
            }
        )
        server.filesystem.create_dir("landing")
        for path in (
            "landing/monthly/holdings_2026-11.parquet",
            "landing/daily/holdings/file_date=2026-11-12/part-0.parquet",
        ):
            with server.filesystem.open_output_stream(path) as out:
                pq.write_table(holdings, out)
        yield {
            "AWS_ENDPOINT_URL": server.endpoint,
            "AWS_ACCESS_KEY_ID": server.access_key,
            "AWS_SECRET_ACCESS_KEY": server.secret_key,
            "AWS_REGION": "us-east-1",
            "LANDING_ENDPOINT": server.endpoint,
            "LANDING_ACCESS_KEY": server.access_key,
            "LANDING_SECRET_KEY": server.secret_key,
        }
    finally:
        server.stop()


# The ports of the SFTP page's servers, fixed so that its locations read as
# a reader's would: the vendor's server, and the jump host that reaches it as
# sftp.vendor.internal.
SFTP_PORT = 2200
JUMP_PORT = 2201


@contextlib.contextmanager
def _sftp() -> Iterator[dict[str, str]]:
    """Starts the vendor's SFTP server and a jump host, for the SFTP page.

    The server holds one day's prices in ``/outbound``. A temporary home
    folder holds the SSH setup of the machine: the user's key in
    ``~/.ssh/id_ed25519`` and both servers in ``~/.ssh/known_hosts``.

    Yields:
        ``HOME``, with no SSH agent; the key's text in ``VENDOR_SFTP_KEY``,
        as a secret store would provide it; and the path of a
        ``known_hosts`` file in ``VENDOR_KNOWN_HOSTS``.
    """
    key_text = (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        )
        .decode()
    )
    key = paramiko.Ed25519Key.from_private_key(io.StringIO(key_text))
    with tempfile.TemporaryDirectory() as scratch:
        root, home = Path(scratch, "server"), Path(scratch, "home")
        (root / "outbound").mkdir(parents=True)
        (root / "outbound" / "prices_20261112.csv").write_text(
            "id,price\n001,12.50\n002,\n003,9.75\n", encoding="utf-8"
        )
        vendor = LocalSshServer(user="acme", user_key=key, root=root, port=SFTP_PORT)
        jump = LocalSshServer(
            user="acme",
            user_key=key,
            forwards={"sftp.vendor.internal": SFTP_PORT},
            port=JUMP_PORT,
        )
        try:
            ssh = home / ".ssh"
            ssh.mkdir(parents=True)
            (ssh / "id_ed25519").write_text(key_text, encoding="utf-8")
            (ssh / "id_ed25519").chmod(0o600)
            known = paramiko.HostKeys()
            for name, server in (
                (f"[127.0.0.1]:{SFTP_PORT}", vendor),
                ("sftp.vendor.internal", vendor),
                (f"[127.0.0.1]:{JUMP_PORT}", jump),
            ):
                known.add(name, server.host_key.get_name(), server.host_key)
            known.save(str(ssh / "known_hosts"))
            yield {
                "HOME": str(home),
                "SSH_AUTH_SOCK": "",
                "VENDOR_SFTP_KEY": key_text,
                "VENDOR_KNOWN_HOSTS": str(ssh / "known_hosts"),
            }
        finally:
            vendor.stop()
            jump.stop()


SERVICES: dict[str, Callable[[], contextlib.AbstractContextManager[dict[str, str]]]] = {
    "s3": _s3,
    "sftp": _sftp,
}
