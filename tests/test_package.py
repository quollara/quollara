import importlib
import subprocess
import sys
from importlib.metadata import version

import pytest

import quollara


class TestPackage:
    @pytest.mark.trino
    def test_importing_trino_handles_does_not_load_driver(self) -> None:
        code = (
            "import sys, quollara; "
            "from quollara.runtimes.trino import TrinoRuntime; "
            "quollara.sources.Trino(connect=lambda: None, "
            "working_catalog='scratch', working_schema='work')"
            ".table('orders', catalog='lake', schema='sales'); "
            "print('trino' in sys.modules)"
        )
        loaded = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        )
        assert loaded.stdout.strip() == "False"

    @pytest.mark.spark
    def test_importing_spark_handles_does_not_load_pyspark(self) -> None:
        code = (
            "import sys, quollara; "
            "from quollara.runtimes.spark import SparkRuntime; "
            "quollara.sources.SparkDataFrame(object()); "
            "print('pyspark' in sys.modules)"
        )
        loaded = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        )
        assert loaded.stdout.strip() == "False"

    @pytest.mark.bigquery
    def test_importing_bigquery_handles_does_not_load_google_client(self) -> None:
        code = (
            "import sys, quollara; "
            "from quollara.runtimes.bigquery import BigQueryRuntime; "
            "quollara.sources.BigQuery().table('project.dataset.table'); "
            "print('google.cloud.bigquery' in sys.modules)"
        )
        loaded = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        )
        assert loaded.stdout.strip() == "False"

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
