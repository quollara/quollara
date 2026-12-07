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
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, date
from decimal import Decimal
from pathlib import Path
from typing import Any

import paramiko  # type: ignore[import-untyped]
import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from support.ckan import FakeCkanPortal
from support.s3 import KeyCheckingS3
from support.ssh import LocalSshServer
from support.web import LocalWebServer

# The objects of the S3 and Google Cloud Storage pages, under their bucket.
_HOLDINGS = (
    "monthly/holdings_2026-11.parquet",
    "daily/holdings/file_date=2026-11-12/part-0.parquet",
)


def _write_holdings(filesystem: pafs.FileSystem, bucket: str) -> None:
    """Writes the holdings of the storage pages to a bucket."""
    holdings = pa.table(
        {
            "account_id": ["A-1", "A-2", None, "A-4"],
            "balance": [120.5, 80.0, 15.25, 300.0],
        }
    )
    for path in _HOLDINGS:
        with filesystem.open_output_stream(f"{bucket}/{path}") as out:
            pq.write_table(holdings, out)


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
        server.filesystem.create_dir("landing")
        _write_holdings(server.filesystem, "landing")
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
    name: str,
    image: str,
    port: str | None,
    environment: dict[str, str],
    ready: list[str],
    options: Sequence[str] = (),
) -> Iterator[str]:
    """Runs a Docker container until the block ends.

    A container left by a run that was stopped before it could clean up has
    the same name, and is removed first, so that it never holds the port.

    Args:
        name: The service's name; the container is ``quollara-docs-NAME``.
        image: The image to run.
        port: The port mapping, such as ``"127.0.0.1:5433:5432"``, or None
            to publish no port.
        environment: The container's environment variables.
        ready: A command, run in the container, that succeeds once the
            service is ready.
        options: More options of ``docker run``, such as a network.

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
    published = [] if port is None else ["-p", port]
    variables = [
        arg for key, value in environment.items() for arg in ("-e", f"{key}={value}")
    ]
    run(
        "run",
        "-d",
        "--rm",
        "--name",
        name,
        *published,
        *variables,
        *options,
        image,
        check=True,
    )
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


# The port of the Trino page's server, over HTTPS.
TRINO_PORT = 18443
_TRINO_PASSWORD = "Orders-read-2026"
# The bcrypt hash of the password of ``checks``, made with
# ``htpasswd -B -C 10``, as Trino's password file holds it.
_TRINO_PASSWORDS = (
    "checks:$2y$10$rTTdNPyn6E322mElsDl18uxVERXq6/93PCAdbQaWJphMrLsorILGm\n"
)
_TRINO_CONFIG = {
    "node.properties": "node.environment=docs\n",
    "jvm.config": "-server\n-Xmx1G\n-XX:+UseG1GC\n-XX:+ExitOnOutOfMemoryError\n",
    "config.properties": (
        "coordinator=true\n"
        "node-scheduler.include-coordinator=true\n"
        "http-server.http.port=8080\n"
        "discovery.uri=http://localhost:8080\n"
        "http-server.https.enabled=true\n"
        "http-server.https.port=8443\n"
        "http-server.https.keystore.path=/etc/trino/server.pem\n"
        "http-server.authentication.type=PASSWORD\n"
        "internal-communication.shared-secret=docs-internal-secret\n"
    ),
    "password-authenticator.properties": (
        "password-authenticator.name=file\nfile.password-file=/etc/trino/password.db\n"
    ),
    "password.db": _TRINO_PASSWORDS,
    "catalog/memory.properties": "connector.name=memory\n",
    "catalog/lake.properties": (
        "connector.name=iceberg\n"
        "iceberg.catalog.type=jdbc\n"
        "iceberg.jdbc-catalog.driver-class=org.postgresql.Driver\n"
        "iceberg.jdbc-catalog.connection-url="
        "jdbc:postgresql://quollara-docs-trino-catalog:5432/catalog\n"
        "iceberg.jdbc-catalog.connection-user=postgres\n"
        "iceberg.jdbc-catalog.connection-password=catalog-secret\n"
        "iceberg.jdbc-catalog.catalog-name=lake\n"
        "iceberg.jdbc-catalog.default-warehouse-dir=local:///warehouse\n"
        "fs.native-local.enabled=true\n"
        "local.location=/warehouse\n"
    ),
}
# The tables of Iceberg's JDBC catalog, which Trino does not create.
_ICEBERG_CATALOG = """
CREATE TABLE iceberg_namespace_properties (
    catalog_name VARCHAR(255) NOT NULL,
    namespace VARCHAR(255) NOT NULL,
    property_key VARCHAR(255),
    property_value VARCHAR(1000),
    PRIMARY KEY (catalog_name, namespace, property_key)
);
CREATE TABLE iceberg_tables (
    catalog_name VARCHAR(255) NOT NULL,
    table_namespace VARCHAR(255) NOT NULL,
    table_name VARCHAR(255) NOT NULL,
    metadata_location VARCHAR(1000),
    previous_metadata_location VARCHAR(1000),
    iceberg_type VARCHAR(5),
    PRIMARY KEY (catalog_name, table_namespace, table_name)
);
"""
_TRINO_SETUP = (
    "CREATE SCHEMA lake.sales",
    "CREATE TABLE lake.sales.orders (order_id integer, order_date date, "
    "amount decimal(10, 2), status varchar)",
    "INSERT INTO lake.sales.orders VALUES "
    "(1, DATE '2026-11-12', 25.00, 'shipped'), "
    "(2, DATE '2026-11-12', -5.00, 'refunded'), "
    "(3, DATE '2026-11-12', NULL, 'pending'), "
    "(4, DATE '2026-11-13', 40.00, 'shipped')",
    "CREATE SCHEMA memory.sales",
    "CREATE SCHEMA memory.quality_work",
    "CREATE TABLE memory.sales.orders AS SELECT * FROM lake.sales.orders",
)


def _tls_files(folder: Path) -> Path:
    """Writes a certificate authority, and a server key and certificate.

    The server's certificate names ``localhost`` and ``127.0.0.1``, and is
    signed by the authority.

    Returns:
        The authority's certificate, ``ca.pem``. The server's key and
        certificate are in ``server.pem``, as Trino reads them.
    """
    from datetime import datetime, timedelta
    from ipaddress import ip_address

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    def named(name: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])

    now = datetime.now(UTC)
    authority_key = ec.generate_private_key(ec.SECP256R1())
    authority = (
        x509.CertificateBuilder()
        .subject_name(named("Docs certificate authority"))
        .issuer_name(named("Docs certificate authority"))
        .public_key(authority_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(authority_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (
        x509.CertificateBuilder()
        .subject_name(named("localhost"))
        .issuer_name(authority.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(authority_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    Path(folder, "server.pem").write_bytes(
        key.private_bytes(
            pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        + certificate.public_bytes(pem)
    )
    authority_file = Path(folder, "ca.pem")
    authority_file.write_bytes(authority.public_bytes(pem))
    return authority_file


@contextlib.contextmanager
def _trino() -> Iterator[dict[str, str]]:
    """Starts Trino 484 with the sales tables of the Trino page.

    Trino serves HTTPS on port 18443, with a certificate from a certificate
    authority of its own, and signs in the user ``checks`` with a password.
    Its catalog ``lake`` holds Iceberg tables, whose catalog is kept in a
    PostgreSQL container on the same Docker network; its catalog ``memory``
    holds tables without versions, and the working schema ``quality_work``.

    Yields:
        The password in ``TRINO_PASSWORD``, as a secret store would provide
        it, and the authority's certificate in ``TRINO_CA_BUNDLE``.
    """
    import trino
    from trino.auth import BasicAuthentication

    network = "quollara-docs-trino"
    docker = dict(os.environ)
    subprocess.run(
        ["docker", "network", "rm", network], env=docker, capture_output=True
    )
    subprocess.run(
        ["docker", "network", "create", network],
        env=docker,
        capture_output=True,
        check=True,
    )
    with contextlib.ExitStack() as stack:
        stack.callback(
            subprocess.run,
            ["docker", "network", "rm", network],
            env=docker,
            capture_output=True,
        )
        catalog = stack.enter_context(
            _container(
                "trino-catalog",
                "postgres:17.6",
                None,
                {"POSTGRES_PASSWORD": "catalog-secret", "POSTGRES_DB": "catalog"},
                ["pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "catalog"],
                ["--network", network],
            )
        )
        subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                catalog,
                "psql",
                "-q",
                "-U",
                "postgres",
                "-d",
                "catalog",
            ],
            input=_ICEBERG_CATALOG,
            text=True,
            env=docker,
            check=True,
            capture_output=True,
        )
        etc = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for name, text in _TRINO_CONFIG.items():
            Path(etc, name).parent.mkdir(exist_ok=True)
            Path(etc, name).write_text(text, encoding="utf-8")
        authority = _tls_files(etc)
        for path in [etc, *etc.rglob("*")]:
            path.chmod(0o755 if path.is_dir() else 0o644)
        stack.enter_context(
            _container(
                "trino",
                "trinodb/trino:484",
                f"127.0.0.1:{TRINO_PORT}:8443",
                {},
                ["true"],
                [
                    "--network",
                    network,
                    "-v",
                    f"{etc}:/etc/trino:ro",
                    "--tmpfs",
                    "/warehouse:uid=1000",
                ],
            )
        )

        def connect() -> Any:
            return trino.dbapi.connect(  # type: ignore[no-untyped-call]
                host="localhost",
                port=TRINO_PORT,
                user="checks",
                auth=BasicAuthentication("checks", _TRINO_PASSWORD),
                http_scheme="https",
                verify=str(authority),
            )

        # Trino answers before it can run queries: wait until one runs.
        deadline = time.monotonic() + 180
        while True:
            try:
                with connect() as connection:
                    connection.cursor().execute("SELECT 1").fetchall()
                break
            except Exception:
                if time.monotonic() > deadline:
                    raise
                time.sleep(2)
        with connect() as connection:
            cursor = connection.cursor()
            for statement in _TRINO_SETUP:
                cursor.execute(statement).fetchall()
        yield {"TRINO_PASSWORD": _TRINO_PASSWORD, "TRINO_CA_BUNDLE": str(authority)}


# The Google Cloud Storage page's bucket, in the test user's project.
GCS_BUCKET = "quollara-docs-landing"


@contextlib.contextmanager
def _gcs() -> Iterator[dict[str, str]]:
    """Writes the Google Cloud Storage page's holdings to its bucket.

    The page reads ``gs://quollara-docs-landing`` with the test user's
    Application Default Credentials, and skips without them. The objects are
    removed after the page.

    Yields:
        A short-lived access token in ``GCS_ACCESS_TOKEN``, and its expiry
        in ``GCS_TOKEN_EXPIRY``, as a token service would provide them.
    """
    import google.auth
    import google.auth.exceptions
    from google.auth.transport.requests import Request

    try:
        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/devstorage.read_only"]
        )
        credentials.refresh(Request())  # type: ignore[no-untyped-call]
    except google.auth.exceptions.GoogleAuthError:
        pytest.skip("Application Default Credentials for the Google Cloud page")
    token, expiry = credentials.token, credentials.expiry
    assert token is not None, "refreshed credentials have a token"
    assert expiry is not None, "refreshed credentials have an expiry"
    filesystem, _ = pafs.FileSystem.from_uri(f"gs://{GCS_BUCKET}")
    _write_holdings(filesystem, GCS_BUCKET)
    try:
        yield {
            "GCS_ACCESS_TOKEN": token,
            "GCS_TOKEN_EXPIRY": expiry.replace(tzinfo=UTC).isoformat(),
        }
    finally:
        for path in _HOLDINGS:
            filesystem.delete_file(f"{GCS_BUCKET}/{path}")


@contextlib.contextmanager
def _bigquery() -> Iterator[dict[str, str]]:
    """Loads the BigQuery page's orders into the test user's project.

    The project is QUOLLARA_BIGQUERY_PROJECT's; the page is skipped without
    it, or without Application Default Credentials. The table
    ``quollara_docs.orders`` is loaded with a load job, which is free, and
    dropped after the page.

    Yields:
        The project in ``GOOGLE_CLOUD_PROJECT``, which the docs show as
        ``my-project``, and a short-lived access token in
        ``BIGQUERY_ACCESS_TOKEN``, as a token service would provide it.
    """
    import google.auth
    import google.auth.exceptions
    from google.auth.transport.requests import Request
    from google.cloud import bigquery

    project = os.environ.get("QUOLLARA_BIGQUERY_PROJECT")
    if not project:
        pytest.skip("set QUOLLARA_BIGQUERY_PROJECT for the BigQuery page")
    try:
        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/bigquery"]
        )
        credentials.refresh(Request())  # type: ignore[no-untyped-call]
    except google.auth.exceptions.GoogleAuthError:
        pytest.skip("Application Default Credentials for the BigQuery page")
    token = credentials.token
    assert token is not None, "refreshed credentials have a token"
    client = bigquery.Client(project=project, location="US")
    table = f"{project}.quollara_docs.orders"
    try:
        client.create_dataset("quollara_docs", exists_ok=True)
        job = client.load_table_from_json(
            [
                {
                    "order_id": 1,
                    "order_date": "2026-11-12",
                    "amount": "25.00",
                    "status": "shipped",
                },
                {
                    "order_id": 2,
                    "order_date": "2026-11-12",
                    "amount": "-5.00",
                    "status": "refunded",
                },
                {
                    "order_id": 3,
                    "order_date": "2026-11-12",
                    "amount": None,
                    "status": "pending",
                },
                {
                    "order_id": 4,
                    "order_date": "2026-11-13",
                    "amount": "40.00",
                    "status": "shipped",
                },
            ],
            table,
            job_config=bigquery.LoadJobConfig(
                schema=[
                    bigquery.SchemaField("order_id", "INT64"),
                    bigquery.SchemaField("order_date", "DATE"),
                    bigquery.SchemaField("amount", "NUMERIC", precision=10, scale=2),
                    bigquery.SchemaField("status", "STRING"),
                ],
                time_partitioning=bigquery.TimePartitioning(field="order_date"),
                write_disposition="WRITE_TRUNCATE",
            ),
        )
        job.result()
        yield {"GOOGLE_CLOUD_PROJECT": project, "BIGQUERY_ACCESS_TOKEN": token}
    finally:
        client.delete_table(table, not_found_ok=True)
        client.close()  # type: ignore[no-untyped-call]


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


# The settings whose values the docs show as placeholders: a test account's
# own names, such as its Google Cloud project, stay out of the docs.
PLACEHOLDERS = {"GOOGLE_CLOUD_PROJECT": "my-project"}

SERVICES: dict[str, Callable[[], contextlib.AbstractContextManager[dict[str, str]]]] = {
    "s3": _s3,
    "sftp": _sftp,
    "postgres": _postgres,
    "mysql": _mysql,
    "sqlserver": _sqlserver,
    "spark": _spark,
    "ckan": _ckan,
    "trino": _trino,
    "gcs": _gcs,
    "bigquery": _bigquery,
    "snowflake": _snowflake,
}
