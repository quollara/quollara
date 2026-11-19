import pytest

from quollara.core.errors import UnsupportedDatasetError
from quollara.runtimes.snowflake import SnowflakeRuntime
from quollara.sources import InMemory


class TestSnowflakeRuntime:
    def test_is_named_for_its_engine(self) -> None:
        assert SnowflakeRuntime().name == "snowflake"

    def test_reads_only_snowflake_tables(self) -> None:
        with (
            pytest.raises(UnsupportedDatasetError, match="native Snowflake SQL"),
            SnowflakeRuntime().bind(InMemory({"a": [1]})),
        ):
            pass
