"""Fixtures for source tests."""

import pytest
from support.ckan import (
    LICENCES_CSV,
    LICENCES_FIELDS,
    LICENCES_ROWS,
    FakeCkanPortal,
)

from quollara.sources import Ckan


@pytest.fixture
def portal(ckan_portal: FakeCkanPortal) -> Ckan:
    ckan_portal.add_table(
        "licences",
        "table-1",
        name="Licences data",
        fields=LICENCES_FIELDS,
        rows=LICENCES_ROWS,
    )
    ckan_portal.add_file(
        "licences",
        "file-1",
        LICENCES_CSV,
        name="Licences data.csv",
        file_format="CSV",
        file_name="licences.csv",
        headers={"Last-Modified": "Sat, 17 Oct 2026 06:11:21 GMT"},
    )
    return Ckan(ckan_portal.url)
