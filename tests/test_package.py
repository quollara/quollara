import importlib
import subprocess
import sys
from importlib.metadata import version

import pytest

import quollara


class TestPackage:
    def test_version_matches_distribution_metadata(self) -> None:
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
    def test_subpackage_is_importable_and_documented(self, module: str) -> None:
        assert importlib.import_module(module).__doc__

    @pytest.mark.polars
    def test_importing_quollara_does_not_load_polars(self) -> None:
        # A fresh interpreter: this one has already loaded Polars.
        code = "import sys, quollara; print('polars' in sys.modules)"
        loaded = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        )
        assert loaded.stdout.strip() == "False"
