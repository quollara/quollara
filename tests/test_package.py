import importlib
from importlib.metadata import version

import pytest

import quollara


def test_version_matches_distribution_metadata() -> None:
    assert quollara.__version__ == version("quollara")


@pytest.mark.parametrize(
    "module",
    [
        "quollara.api",
        "quollara.core",
        "quollara.sources",
        "quollara.rules",
        "quollara.runtimes",
        "quollara.report",
        "quollara.export",
    ],
)
def test_subpackage_is_importable_and_documented(module: str) -> None:
    assert importlib.import_module(module).__doc__
