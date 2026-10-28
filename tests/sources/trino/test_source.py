import sys
from typing import Any
from unittest.mock import create_autospec

import pytest

from quollara.core.errors import MissingDependencyError, UnsupportedDatasetError
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources.trino import Trino


class TestTrino:
    def test_selection_and_binding_do_not_connect(self) -> None:
        mock_connect = create_autospec(lambda: None)
        source = Trino(
            connect=mock_connect, working_catalog="memory", working_schema="w"
        )
        table = source.table('a"b', catalog="c", schema="s.p", order_by=["id"])
        assert table.path == ("c", "s.p", 'a"b')
        assert table.name == 'c.s.p.a"b'
        assert table.dialect == "trino"
        assert table.order_by == ("id",)
        from quollara.runtimes.trino import TrinoRuntime

        TrinoRuntime().bind(table)
        with pytest.raises(UnsupportedDatasetError):
            PolarsRuntime().bind(table)
        mock_connect.assert_not_called()

    def test_is_refused_without_the_trino_extra(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "trino", None)
        with pytest.raises(MissingDependencyError) as excinfo:
            Trino(connect=lambda: None)
        assert str(excinfo.value) == (
            "Trino tables need the trino extra: pip install 'quollara[trino]'"
        )

    @pytest.mark.parametrize("timeout", [0, -1, True, 1.5])
    def test_invalid_timeouts_are_rejected(self, timeout: Any) -> None:
        with pytest.raises(ValueError, match="timeout"):
            Trino(
                connect=lambda: None,
                working_catalog="m",
                working_schema="w",
                timeout=timeout,
            )

    def test_working_location_is_both_parts_or_neither(self) -> None:
        with pytest.raises(ValueError, match="both"):
            Trino(connect=lambda: None, working_catalog="m")
        assert Trino(connect=lambda: None).working_schema is None

    def test_requires_a_factory(self) -> None:
        with pytest.raises(TypeError, match="factory"):
            Trino(connect=None, working_catalog="m", working_schema="w")  # type: ignore[arg-type]

    @pytest.mark.parametrize("name", ["", "a\x00b"])
    def test_rejects_invalid_identifiers(self, name: str) -> None:
        with pytest.raises(ValueError, match="identifiers"):
            Trino(connect=lambda: None, working_catalog=name, working_schema="w")
        source = Trino(connect=lambda: None, working_catalog="m", working_schema="w")
        with pytest.raises(ValueError, match="identifiers"):
            source.table(name, catalog="c", schema="s")

    def test_validates_order_and_display_name(self) -> None:
        source = Trino(connect=lambda: None, working_catalog="m", working_schema="w")
        with pytest.raises(TypeError, match="sequence"):
            source.table("x", catalog="c", schema="s", order_by="id")
        with pytest.raises(ValueError, match="non-empty"):
            source.table("x", catalog="c", schema="s", name="")
        with pytest.raises(ValueError, match="identifiers"):
            source.table("x", catalog="c", schema="s", order_by=[""])
