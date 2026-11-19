import pytest

from quollara.core.errors import UnsupportedDatasetError
from quollara.runtimes.postgres import PostgreSQLRuntime
from quollara.sources import InMemory


class TestPostgreSQLRuntime:
    def test_is_named_for_its_engine(self) -> None:
        assert PostgreSQLRuntime().name == "postgres"

    def test_reads_only_postgresql_tables(self) -> None:
        with (
            pytest.raises(UnsupportedDatasetError, match="native PostgreSQL SQL"),
            PostgreSQLRuntime().bind(InMemory({"a": [1]})),
        ):
            pass
