"""The services that pages of the user guide run against, by name.

A page that holds ``<!-- service: NAME -->`` runs with that service started
and its settings in the environment, so its code connects as a reader's
would, and its outputs are real. Each service holds the data its page
describes.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import paramiko  # type: ignore[import-untyped]
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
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


@contextlib.contextmanager
def _container(
    image: str, port: str, environment: dict[str, str], ready: list[str]
) -> Iterator[str]:
    """Runs a Docker container until the block ends.

    Args:
        image: The image to run.
        port: The port mapping, such as ``"127.0.0.1:5433:5432"``.
        environment: The container's environment variables.
        ready: A command, run in the container, that succeeds once the
            service is ready.

    Yields:
        The container's name, for ``docker exec``.
    """
    name = f"quollara-docs-{uuid.uuid4().hex[:8]}"
    options = [
        arg for key, value in environment.items() for arg in ("-e", f"{key}={value}")
    ]
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "-p", port, *options, image],
        check=True,
        capture_output=True,
    )
    try:
        deadline = time.monotonic() + 120
        while subprocess.run(
            ["docker", "exec", name, *ready], capture_output=True
        ).returncode:
            if time.monotonic() > deadline:
                raise RuntimeError(f"{image} was not ready within 120 seconds")
            time.sleep(1)
        yield name
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True)


# The port of the PostgreSQL page's server: not 5432, which a developer's own
# server may hold.
POSTGRES_PORT = 5433
_POSTGRES_SETUP = """
CREATE ROLE checks LOGIN PASSWORD 'checks-secret';
CREATE TABLE public.orders (
    order_id integer PRIMARY KEY,
    order_date date NOT NULL,
    amount numeric(10, 2),
    status text
);
INSERT INTO public.orders VALUES
    (1, '2026-11-12', 25.00, 'shipped'),
    (2, '2026-11-12', -5.00, 'refunded'),
    (3, '2026-11-12', NULL, 'pending'),
    (4, '2026-11-13', 40.00, 'shipped');
GRANT USAGE ON SCHEMA public TO checks;
GRANT SELECT ON public.orders TO checks;
"""


@contextlib.contextmanager
def _postgres() -> Iterator[dict[str, str]]:
    """Starts PostgreSQL 17.6 with the sales database of the PostgreSQL page.

    Yields:
        The ``PG*`` variables that libpq reads, for the user ``checks``, and
        its password in ``SALES_DB_PASSWORD``, as a secret store would
        provide it.
    """
    with _container(
        "postgres:17.6",
        f"127.0.0.1:{POSTGRES_PORT}:5432",
        {"POSTGRES_PASSWORD": "admin-secret", "POSTGRES_DB": "sales"},
        ["pg_isready", "-U", "postgres", "-d", "sales", "-h", "127.0.0.1"],
    ) as name:
        subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                name,
                "psql",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "postgres",
                "-d",
                "sales",
            ],
            input=_POSTGRES_SETUP,
            text=True,
            check=True,
            capture_output=True,
        )
        yield {
            "PGHOST": "127.0.0.1",
            "PGPORT": str(POSTGRES_PORT),
            "PGDATABASE": "sales",
            "PGUSER": "checks",
            "PGPASSWORD": "checks-secret",
            "SALES_DB_PASSWORD": "checks-secret",
        }


_SNOWFLAKE_SETTINGS = (
    "ACCOUNT",
    "USER",
    "PRIVATE_KEY_FILE",
    "ROLE",
    "WAREHOUSE",
    "DATABASE",
    "SCHEMA",
)


@contextlib.contextmanager
def _snowflake() -> Iterator[dict[str, str]]:
    """Provides the Snowflake page's account, from QUOLLARA_SNOWFLAKE_*.

    Nothing is started: the page reads the test user's account, whose schema
    holds ``GREEN_TRIPS``, the green taxi trips of January 2024. A temporary
    Snowflake home folder holds its connection, named ``analytics``.

    Yields:
        ``SNOWFLAKE_HOME``, and the ``SNOWFLAKE_*`` values that the page
        reads as a secret store would provide them, with the private key's
        text in ``SNOWFLAKE_PRIVATE_KEY``.
    """
    settings = {
        name: os.environ.get(f"QUOLLARA_SNOWFLAKE_{name}")
        for name in _SNOWFLAKE_SETTINGS
    }
    if not all(settings.values()):
        pytest.skip("set the QUOLLARA_SNOWFLAKE_* settings for the Snowflake page")
    values = {name: str(value) for name, value in settings.items()}
    with tempfile.TemporaryDirectory() as home:
        connections = Path(home, "connections.toml")
        connections.write_text(
            "[analytics]\n"
            + "".join(f'{name.lower()} = "{value}"\n' for name, value in values.items())
            + 'authenticator = "SNOWFLAKE_JWT"\n',
            encoding="utf-8",
        )
        connections.chmod(0o600)
        key = Path(values.pop("PRIVATE_KEY_FILE")).read_text(encoding="utf-8")
        yield {
            "SNOWFLAKE_HOME": home,
            "SNOWFLAKE_PRIVATE_KEY": key,
            **{f"SNOWFLAKE_{name}": value for name, value in values.items()},
        }


SERVICES: dict[str, Callable[[], contextlib.AbstractContextManager[dict[str, str]]]] = {
    "s3": _s3,
    "sftp": _sftp,
    "postgres": _postgres,
    "snowflake": _snowflake,
}
