"""Shared test configuration."""

import subprocess
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

import grimp
import pytest
from hypothesis import settings
from jsonschema import Draft202012Validator
from support.affected import PACKAGE, Rule, Selection, changed_paths, select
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
    parser.addoption(
        "--affected-since",
        metavar="COMMIT",
        help=(
            "leave out the tests of integrations that no change since COMMIT, "
            "such as origin/main, can affect"
        ),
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


ROOT = Path(__file__).parent.parent

_SELECTION = pytest.StashKey[Selection | None]()
_HEADER = pytest.StashKey[list[str]]()


def integrations(config: pytest.Config) -> frozenset[str]:
    """Returns the integrations' markers: every registered marker but live."""
    names = (line.split(":", 1)[0].strip() for line in config.getini("markers"))
    return frozenset(names) - {"live"}


def pytest_configure(config: pytest.Config) -> None:
    """Decides, for --affected-since, the tests the changes need."""
    since = config.getoption("affected_since")
    config.stash[_SELECTION] = None
    config.stash[_HEADER] = []
    if since is None:
        return
    try:
        paths = changed_paths(since, ROOT)
    except (OSError, subprocess.CalledProcessError) as error:
        detail = str(getattr(error, "stderr", None) or error).strip()
        detail = detail.splitlines()[0] if detail else type(error).__name__
        config.stash[_HEADER] = [
            f"affected since {since}: could not list the changes ({detail});"
            " every test runs"
        ]
        return
    rule = Rule(integrations(config), grimp.build_graph(PACKAGE, cache_dir=None))
    selection = select(paths, rule)
    config.stash[_SELECTION] = selection
    affected = selection.integrations
    by_path: dict[str, list[str]] = {}
    for name, path in affected.items():
        by_path.setdefault(path, []).append(name)
    runs = "; ".join(f"{', '.join(n)} ({p})" for p, n in sorted(by_path.items()))
    left_out = ", ".join(sorted(rule.integrations - affected.keys()))
    config.stash[_HEADER] = [
        f"affected since {since}: {len(paths)} changed files",
        f"  integrations run: {runs or 'none'}",
        f"  integrations left out: {left_out or 'none'}",
    ]


def pytest_report_header(config: pytest.Config) -> list[str]:
    return config.stash[_HEADER]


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
    selection = config.stash[_SELECTION]
    if selection is not None:
        _keep_affected(config, items, selection)


def _keep_affected(
    config: pytest.Config, items: list[pytest.Item], selection: Selection
) -> None:
    """Leaves out the tests of integrations no change affects."""
    names = integrations(config)
    kept: list[pytest.Item] = []
    left_out: list[pytest.Item] = []
    for item in items:
        markers = {marker.name for marker in item.iter_markers()} & names
        path = PurePosixPath(item.path.relative_to(ROOT).as_posix())
        (kept if selection.keeps(path, markers) else left_out).append(item)
    config.hook.pytest_deselected(items=left_out)
    items[:] = kept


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
