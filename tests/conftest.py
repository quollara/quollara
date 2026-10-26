"""Shared test configuration."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import settings
from support.ckan import FakeCkanPortal
from support.s3 import LocalS3
from support.web import LocalWebServer

# Generated-data tests are deterministic and keep no example database. The
# default profile is quick; run the thorough one before merging:
#   uv run pytest --hypothesis-profile=thorough
settings.register_profile(
    "fast", max_examples=100, derandomize=True, database=None, deadline=None
)
settings.register_profile(
    "thorough", max_examples=2000, derandomize=True, database=None, deadline=None
)
settings.load_profile("fast")


# Each integration's tests carry its marker, so a change to one integration
# can run just them, as in pytest -m ckan. Tests of an integration outside its
# folder mark themselves.
FOLDER_MARKERS = {
    "sources/ckan": "ckan",
    "runtimes/polars": "polars",
    "sources/bigquery": "bigquery",
    "runtimes/bigquery": "bigquery",
    "sources/spark": "spark",
    "runtimes/spark": "spark",
    "sources/sqlserver": "sqlserver",
    "runtimes/sqlserver": "sqlserver",
    "sources/trino": "trino",
    "runtimes/trino": "trino",
}


@pytest.hookimpl(tryfirst=True)  # before -m selects by marker
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    tests = Path(__file__).parent
    for item in items:
        folder = item.path.parent.relative_to(tests)
        for prefix, marker in FOLDER_MARKERS.items():
            if folder.is_relative_to(prefix):
                item.add_marker(marker)


@pytest.fixture
def web_server() -> Iterator[LocalWebServer]:
    """A real HTTP server on localhost, for sources that download."""
    server = LocalWebServer()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def ckan_portal(web_server: LocalWebServer) -> FakeCkanPortal:
    """A small CKAN portal on the local web server."""
    return FakeCkanPortal(web_server)


@pytest.fixture(scope="session")
def s3_server() -> Iterator[LocalS3]:
    """One local S3 server for the whole test session."""
    server = LocalS3()
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def s3(s3_server: LocalS3, monkeypatch: pytest.MonkeyPatch) -> LocalS3:
    """The local S3 server, with s3:// URIs pointed at it for this test."""
    for name, value in s3_server.environment.items():
        monkeypatch.setenv(name, value)
    return s3_server
