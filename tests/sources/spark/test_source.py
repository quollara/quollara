import sys
from typing import Any

import pytest

from quollara.core.errors import MissingDependencyError
from quollara.sources import SparkDataFrame


class TestSparkDataFrame:
    def test_handle_is_lazy_and_declares_a_native_capability(self) -> None:
        frame: Any = object()
        source = SparkDataFrame(frame, name="orders", order_by=["id"])
        assert source.frame is frame
        assert source.name == "orders"
        assert source.dialect == "spark"
        assert source.order_by == ("id",)
        assert source.open_sql() is not None

    def test_is_refused_without_pyspark(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(sys.modules, "pyspark", None)
        frame: Any = object()
        with pytest.raises(MissingDependencyError) as excinfo:
            SparkDataFrame(frame)
        assert str(excinfo.value) == (
            "Spark DataFrames need the spark extra: pip install 'quollara[spark]'"
        )

    @pytest.mark.parametrize(
        ("options", "error"),
        [
            ({"name": ""}, ValueError),
            ({"order_by": "id"}, TypeError),
            ({"order_by": [""]}, ValueError),
            ({"order_by": [1]}, ValueError),
            ({"fingerprint_rows": "false"}, TypeError),
        ],
    )
    def test_invalid_options_fail_without_execution(
        self, options: dict[str, Any], error: type[Exception]
    ) -> None:
        frame: Any = object()
        with pytest.raises(error):
            SparkDataFrame(frame, **options)
