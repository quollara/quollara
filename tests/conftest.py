"""Shared test configuration."""

from collections.abc import Iterator

import pytest
from hypothesis import settings
from support.ckan import FakeCkanPortal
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
