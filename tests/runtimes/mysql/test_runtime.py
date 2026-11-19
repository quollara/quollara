import pytest

from quollara.core.errors import UnsupportedDatasetError
from quollara.runtimes.mysql import MySQLRuntime
from quollara.sources import InMemory


class TestMySQLRuntime:
    def test_is_named_for_its_engine(self) -> None:
        assert MySQLRuntime().name == "mysql"

    def test_reads_only_mysql_tables(self) -> None:
        with (
            pytest.raises(UnsupportedDatasetError, match="native MySQL SQL"),
            MySQLRuntime().bind(InMemory({"a": [1]})),
        ):
            pass
