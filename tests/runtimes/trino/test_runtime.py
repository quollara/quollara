import pyarrow as pa
import pytest
from support.datasets import CountingDataset
from support.sql import SQLiteDataset

from quollara.core.errors import UnsupportedDatasetError
from quollara.runtimes.trino import TrinoRuntime


class TestTrinoRuntime:
    def test_refuses_other_datasets_before_reading(self) -> None:
        dataset = CountingDataset({"n": [1]})
        message = "native Trino SQL relations, and CountingDataset offers none"
        with pytest.raises(UnsupportedDatasetError, match=message) as excinfo:
            TrinoRuntime().bind(dataset)
        assert excinfo.value.helps == "Select an existing Trino table or view."
        assert dataset.snapshots == 0
        assert TrinoRuntime().name == "trino"

    def test_binds_its_own_dialect_without_opening_the_read(self) -> None:
        dataset = SQLiteDataset(pa.table({"n": [1]}))
        dataset.dialect = "trino"
        TrinoRuntime().bind(dataset)
        assert dataset.relation.held is False
