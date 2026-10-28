import sys
from typing import Any
from unittest.mock import create_autospec

import pytest

from quollara.core.errors import MissingDependencyError, UnsupportedDatasetError
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources.sqlserver import SQLServer


class TestSQLServer:
    def test_construction_and_selection_do_not_connect(self) -> None:
        mock_connect = create_autospec(lambda: None)
        source = SQLServer(connect=mock_connect)
        table = source.table("a]b", schema="odd.schema", order_by=["id"])
        assert table.name == "odd.schema.a]b"
        assert table.dialect == "sqlserver"
        assert table.order_by == ("id",)
        with pytest.raises(UnsupportedDatasetError):
            PolarsRuntime().bind(table)
        mock_connect.assert_not_called()

    def test_is_refused_without_the_sqlserver_extra(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "mssql_python", None)
        with pytest.raises(MissingDependencyError) as excinfo:
            SQLServer(connection_string="x")
        assert str(excinfo.value) == (
            "SQL Server tables need the sqlserver extra: "
            "pip install 'quollara[sqlserver]'"
        )

    @pytest.mark.parametrize(
        "kwargs",
        [
            {},
            {"connection_string": ""},
            {"connection_string": "x", "connect": lambda: None},
            {"connection_string": "x", "timeout": 0},
            {"connection_string": "x", "timeout": True},
            {"connection_string": "x", "timeout": 1.5},
        ],
    )
    def test_invalid_access_and_timeouts_are_rejected(
        self, kwargs: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError, match=r"exactly one|timeout"):
            SQLServer(**kwargs)

    @pytest.mark.parametrize("name", ["", "x" * 129, "a\x00b"])
    def test_invalid_identifiers_are_rejected(self, name: str) -> None:
        with pytest.raises(ValueError, match="identifiers"):
            SQLServer(connection_string="x").table(name)

    def test_ordering_and_display_name_are_validated(self) -> None:
        source = SQLServer(connection_string="x")
        with pytest.raises(TypeError):
            source.table("x", order_by="id")
        with pytest.raises(ValueError, match="non-empty"):
            source.table("x", name="")
        with pytest.raises(ValueError, match="identifiers"):
            source.table("x", order_by=[""])
