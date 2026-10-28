import math
import sys
from unittest.mock import create_autospec

import pytest
from google.cloud import bigquery

from quollara.core.dataset import SnapshotDataset
from quollara.core.errors import MissingDependencyError
from quollara.core.sql import SqlDataset
from quollara.sources.bigquery import BigQuery


class TestBigQuery:
    def test_table_handles_do_not_authenticate_or_read(self) -> None:
        mock_client = create_autospec(bigquery.Client, instance=True)
        table = BigQuery(client=mock_client).table(
            "project.dataset.table", order_by=["id"]
        )
        assert table.name == "project.dataset.table"
        assert table.dialect == "bigquery"
        assert isinstance(table, SqlDataset)
        assert not isinstance(table, SnapshotDataset)
        assert mock_client.mock_calls == []

    def test_is_refused_without_the_bigquery_extra(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "google.cloud.bigquery", None)
        with pytest.raises(MissingDependencyError) as excinfo:
            BigQuery(project="project")
        assert str(excinfo.value) == (
            "BigQuery tables need the bigquery extra: pip install 'quollara[bigquery]'"
        )

    @pytest.mark.parametrize(
        "table_id",
        [
            "table",
            "dataset.table",
            "project.dataset.",
            "project.ds.table;DROP",
            "project.ds.table$20260101",
        ],
    )
    def test_invalid_table_paths_are_refused(self, table_id: str) -> None:
        with pytest.raises(ValueError, match="fully qualified"):
            BigQuery().table(table_id)

    @pytest.mark.parametrize("cap", [0, -1, True, 1.2])
    def test_invalid_job_caps_are_refused(self, cap: int) -> None:
        with pytest.raises(ValueError, match="positive integer"):
            BigQuery(maximum_bytes_billed=cap)

    @pytest.mark.parametrize("timeout", [0, -1, math.nan, math.inf])
    def test_invalid_timeouts_are_refused(self, timeout: float) -> None:
        with pytest.raises(ValueError, match="positive and finite"):
            BigQuery(timeout=timeout)

    def test_name_and_ordering_are_validated(self) -> None:
        source = BigQuery()
        with pytest.raises(ValueError, match="name"):
            source.table("project.dataset.table", name="")
        with pytest.raises(TypeError, match="sequence"):
            source.table("project.dataset.table", order_by="id")
        with pytest.raises(ValueError, match="non-empty"):
            source.table("project.dataset.table", order_by=[""])


class TestBigQueryTable:
    def test_opening_a_context_does_not_read_until_entered(self) -> None:
        mock_client = create_autospec(bigquery.Client, instance=True)
        table = BigQuery(client=mock_client).table(
            "project.dataset.table", name="orders"
        )
        table.open_sql()
        assert table.name == "orders"
        assert mock_client.mock_calls == []
