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
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import paramiko  # type: ignore[import-untyped]
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from support.ckan import FakeCkanPortal
from support.s3 import KeyCheckingS3
from support.ssh import LocalSshServer
from support.web import LocalWebServer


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
    name: str, image: str, port: str, environment: dict[str, str], ready: list[str]
) -> Iterator[str]:
    """Runs a Docker container until the block ends.

    A container left by a run that was stopped before it could clean up has
    the same name, and is removed first, so that it never holds the port.

    Args:
        name: The service's name; the container is ``quollara-docs-NAME``.
        image: The image to run.
        port: The port mapping, such as ``"127.0.0.1:5433:5432"``.
        environment: The container's environment variables.
        ready: A command, run in the container, that succeeds once the
            service is ready.

    Yields:
        The container's name, for ``docker exec``.
    """
    name = f"quollara-docs-{name}"
    # A page's service can change HOME, where Docker keeps its context, so
    # every command talks to the daemon this one started on.
    docker = dict(os.environ)

    def run(*args: str, check: bool = False) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["docker", *args], env=docker, capture_output=True, check=check
        )

    run("rm", "-f", name)
    options = [
        arg for key, value in environment.items() for arg in ("-e", f"{key}={value}")
    ]
    run("run", "-d", "--rm", "--name", name, "-p", port, *options, image, check=True)
    try:
        deadline = time.monotonic() + 120
        while run("exec", name, *ready).returncode:
            if time.monotonic() > deadline:
                raise RuntimeError(f"{image} was not ready within 120 seconds")
            time.sleep(1)
        yield name
    finally:
        run("stop", name)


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
        "postgres",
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


# The port of the MySQL page's server: not 3306, which a developer's own
# server may hold.
MYSQL_PORT = 3307
_MYSQL_SETUP = """
CREATE DATABASE sales;
CREATE TABLE sales.orders (
    order_id INT PRIMARY KEY,
    order_date DATE NOT NULL,
    amount DECIMAL(10, 2),
    status VARCHAR(20)
) ENGINE = InnoDB;
INSERT INTO sales.orders VALUES
    (1, '2026-11-12', 25.00, 'shipped'),
    (2, '2026-11-12', -5.00, 'refunded'),
    (3, '2026-11-12', NULL, 'pending'),
    (4, '2026-11-13', 40.00, 'shipped');
CREATE USER 'checks'@'%' IDENTIFIED BY 'checks-secret';
GRANT SELECT ON sales.* TO 'checks'@'%';
"""


@contextlib.contextmanager
def _mysql() -> Iterator[dict[str, str]]:
    """Starts MySQL 8.4 with the sales database of the MySQL page.

    A temporary home folder holds ``~/.my.cnf``, whose ``[client]`` section
    connects as the user ``checks``, who may only read ``sales``.

    Yields:
        ``HOME``, and the password in ``SALES_DB_PASSWORD``, as a secret
        store would provide it.
    """
    with (
        _container(
            "mysql",
            "mysql:8.4",
            f"127.0.0.1:{MYSQL_PORT}:3306",
            {"MYSQL_ROOT_PASSWORD": "admin-secret"},
            ["mysqladmin", "ping", "-h", "127.0.0.1", "-uroot", "-padmin-secret"],
        ) as name,
        tempfile.TemporaryDirectory() as home,
    ):
        subprocess.run(
            ["docker", "exec", "-i", name, "mysql", "-uroot", "-padmin-secret"],
            input=_MYSQL_SETUP,
            text=True,
            check=True,
            capture_output=True,
        )
        options = Path(home, ".my.cnf")
        options.write_text(
            "[client]\n"
            "host = 127.0.0.1\n"
            f"port = {MYSQL_PORT}\n"
            "user = checks\n"
            "password = checks-secret\n",
            encoding="utf-8",
        )
        options.chmod(0o600)
        yield {"HOME": home, "SALES_DB_PASSWORD": "checks-secret"}


# The port of the SQL Server page's server: not 1433, which a developer's own
# server may hold.
SQLSERVER_PORT = 14330
_SQLSERVER_ADMIN = ("-S", "localhost", "-U", "sa", "-P", "Admin-secret-1", "-C")
_SQLSERVER_SETUP = """
CREATE DATABASE sales;
GO
ALTER DATABASE sales SET ALLOW_SNAPSHOT_ISOLATION ON;
GO
USE sales;
CREATE TABLE dbo.orders (
    order_id INT PRIMARY KEY,
    order_date DATE NOT NULL,
    amount DECIMAL(10, 2),
    status NVARCHAR(20)
);
INSERT INTO dbo.orders VALUES
    (1, '2026-11-12', 25.00, N'shipped'),
    (2, '2026-11-12', -5.00, N'refunded'),
    (3, '2026-11-12', NULL, N'pending'),
    (4, '2026-11-13', 40.00, N'shipped');
CREATE LOGIN checks WITH PASSWORD = 'Orders-read-2026';
CREATE USER checks FOR LOGIN checks;
GRANT SELECT ON dbo.orders TO checks;
GO
"""


@contextlib.contextmanager
def _sqlserver() -> Iterator[dict[str, str]]:
    """Starts SQL Server 2022 with the sales database of the SQL Server page.

    The database allows snapshot isolation, and the login ``checks`` may
    only read ``dbo.orders``.

    Yields:
        The connection string in ``SALES_DB_CONNECTION``, and the password in
        ``SALES_DB_PASSWORD``, as a secret store would provide them.
    """
    sqlcmd = "/opt/mssql-tools18/bin/sqlcmd"
    with _container(
        "sqlserver",
        "mcr.microsoft.com/mssql/server:2022-latest",
        f"127.0.0.1:{SQLSERVER_PORT}:1433",
        {"ACCEPT_EULA": "Y", "MSSQL_SA_PASSWORD": "Admin-secret-1"},
        [sqlcmd, *_SQLSERVER_ADMIN, "-Q", "SELECT 1"],
    ) as name:
        subprocess.run(
            ["docker", "exec", "-i", name, sqlcmd, *_SQLSERVER_ADMIN, "-b"],
            input=_SQLSERVER_SETUP,
            text=True,
            check=True,
            capture_output=True,
        )
        yield {
            "SALES_DB_CONNECTION": (
                f"Server=127.0.0.1,{SQLSERVER_PORT};Database=sales;"
                "UID=checks;PWD=Orders-read-2026;TrustServerCertificate=yes"
            ),
            "SALES_DB_PASSWORD": "Orders-read-2026",
        }


@contextlib.contextmanager
def _spark() -> Iterator[dict[str, str]]:
    """Writes the Spark page's orders, and stops its Spark session after.

    The page reads ``orders/``, a Parquet folder in the current folder, with
    a local Spark session of its own.

    Yields:
        No settings: the page's session needs none.
    """
    folder = Path("orders")
    folder.mkdir()
    pq.write_table(
        pa.table(
            {
                "order_id": pa.array([1, 2, 3, 4], pa.int32()),
                "order_date": pa.array(
                    [date(2026, 11, 12)] * 3 + [date(2026, 11, 13)], pa.date32()
                ),
                "amount": pa.array(
                    [Decimal("25.00"), Decimal("-5.00"), None, Decimal("40.00")],
                    pa.decimal128(10, 2),
                ),
                "status": ["shipped", "refunded", "pending", "shipped"],
            }
        ),
        folder / "part-0.parquet",
    )
    try:
        yield {}
    finally:
        from pyspark.sql import SparkSession

        session = SparkSession.getActiveSession()
        if session is not None:
            session.stop()


# The port of the CKAN page's portal.
CKAN_PORT = 8899
_ORDERS_CSV = (
    b"order_id,order_date,amount,status\n"
    b"1,2026-11-12,25.00,shipped\n"
    b"2,2026-11-12,-5.00,refunded\n"
    b"3,2026-11-12,,pending\n"
)


@contextlib.contextmanager
def _ckan() -> Iterator[dict[str, str]]:
    """Serves the CKAN page's portal, on port 8899.

    Its dataset ``daily-orders`` holds a datastore table of orders, and the
    orders of 12 November 2026 as a CSV file.

    Yields:
        No settings: the portal is public.
    """
    web = LocalWebServer(port=CKAN_PORT)
    try:
        portal = FakeCkanPortal(web)
        portal.add_table(
            "daily-orders",
            "6b1f6e2c-3d4a-4f5e-9a7b-2c8d1e0f4a51",
            name="Orders",
            fields=[
                ("order_id", "int"),
                ("order_date", "date"),
                ("amount", "numeric"),
                ("status", "text"),
            ],
            rows=[
                (1, date(2026, 11, 12), Decimal("25.00"), "shipped"),
                (2, date(2026, 11, 12), Decimal("-5.00"), "refunded"),
                (3, date(2026, 11, 12), None, "pending"),
                (4, date(2026, 11, 13), Decimal("40.00"), "shipped"),
            ],
        )
        portal.add_file(
            "daily-orders",
            "9d3c2b1a-8e7f-4a6b-b5c4-d3e2f1a0b9c8",
            _ORDERS_CSV,
            name="Orders of 12 November 2026",
            file_format="CSV",
            file_name="orders_20261112.csv",
        )
        yield {}
    finally:
        web.close()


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
    "mysql": _mysql,
    "sqlserver": _sqlserver,
    "spark": _spark,
    "ckan": _ckan,
    "snowflake": _snowflake,
}
