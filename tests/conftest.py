"""Shared test configuration."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from hypothesis import settings
from jsonschema import Draft202012Validator
from support.ckan import FakeCkanPortal
from support.s3 import LocalS3
from support.web import LocalWebServer

from quollara.core.record import schema
from quollara.core.result import RunResult

_RECORD_VALIDATOR = Draft202012Validator(schema())


@pytest.fixture(autouse=True)
def validate_run_documents(monkeypatch: pytest.MonkeyPatch) -> None:
    """Validate every run document produced by a test against the public schema."""
    original = RunResult.to_dict

    def checked(result: RunResult) -> dict[str, Any]:
        document = original(result)
        _RECORD_VALIDATOR.validate(document)
        return document

    monkeypatch.setattr(RunResult, "to_dict", checked)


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


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live",
        action="store_true",
        help="also run the live tests, which need the network or a running service",
    )


# Each integration's tests carry its marker, so a change to one integration
# can run just them, as in pytest -m ckan. Tests of an integration outside its
# folder mark themselves, as do live tests outside tests/live.
FOLDER_MARKERS = {
    "live": "live",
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
    "sources/postgres": "postgres",
    "runtimes/postgres": "postgres",
    "sources/mysql": "mysql",
    "runtimes/mysql": "mysql",
    "sources/snowflake": "snowflake",
    "runtimes/snowflake": "snowflake",
    "runtimes/_sql": "sql",
}

# The engines that share the SQL compiler in runtimes/_sql. pytest -m sql
# runs them all, as a change to that compiler needs.
SQL_ENGINES = (
    "bigquery",
    "spark",
    "sqlserver",
    "trino",
    "postgres",
    "mysql",
    "snowflake",
)


@pytest.hookimpl(tryfirst=True)  # before -m selects by marker
def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    tests = Path(__file__).parent
    for item in items:
        folder = item.path.parent.relative_to(tests)
        for prefix, marker in FOLDER_MARKERS.items():
            if folder.is_relative_to(prefix):
                item.add_marker(marker)
        if any(item.get_closest_marker(engine) for engine in SQL_ENGINES):
            item.add_marker("sql")
    # Whatever -m selects, live tests run only with --live, so that a run such
    # as -m bigquery never starts a billed job.
    if not config.getoption("live"):
        live = [item for item in items if item.get_closest_marker("live")]
        config.hook.pytest_deselected(items=live)
        items[:] = [item for item in items if not item.get_closest_marker("live")]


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
