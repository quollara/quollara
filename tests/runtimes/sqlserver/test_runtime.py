import pyarrow as pa
import pytest
from support.datasets import CountingDataset
from support.sql import SQLiteDataset

from quollara.core.errors import UnsupportedDatasetError
from quollara.runtimes.sqlserver import SQLServerRuntime


class TestSQLServerRuntime:
    def test_refuses_other_datasets_before_reading(self) -> None:
        dataset = CountingDataset({"n": [1]})
        message = "native SQL Server SQL relations, and CountingDataset offers none"
        with pytest.raises(UnsupportedDatasetError, match=message) as excinfo:
            SQLServerRuntime().bind(dataset)
        assert excinfo.value.helps == "Upload data outside Quollara."
        assert dataset.snapshots == 0
        assert SQLServerRuntime().name == "sqlserver"

    def test_binds_its_own_dialect_without_opening_the_read(self) -> None:
        dataset = SQLiteDataset(pa.table({"n": [1]}))
        dataset.dialect = "sqlserver"
        SQLServerRuntime().bind(dataset)
        assert dataset.relation.held is False
