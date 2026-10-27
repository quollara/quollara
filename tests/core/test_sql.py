from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pyarrow as pa
import pytest
from support.sql import SQLiteDataset

from quollara.core.errors import ExecutionError, SourceError
from quollara.core.sql import SqlQuery, SqlWhere, open_read, unused_identifier


class TestUnusedIdentifier:
    def test_case_folding_and_repeated_collisions_are_avoided(self) -> None:
        assert unused_identifier("_value", ["_VALUE", "__value"]) == "___value"


class Failing:
    """A SQL dataset whose read fails as it opens."""

    name = "orders"
    dialect = "sqlite"

    def __init__(self, error: Exception) -> None:
        self.error = error

    @contextmanager
    def open_sql(self, where: SqlWhere | None = None) -> Iterator[Any]:
        raise self.error
        yield


class TestOpenRead:
    @pytest.mark.parametrize(
        ("error", "message"),
        [
            (KeyError("token"), "'token'"),
            (SourceError("table not found"), "table not found"),
        ],
        ids=["unexpected", "source_error"],
    )
    def test_names_the_dataset_in_any_failure_to_open(
        self, error: Exception, message: str
    ) -> None:
        with pytest.raises(SourceError) as excinfo, open_read(Failing(error)):
            pytest.fail("a failed read must not open")

        assert str(excinfo.value) == f"could not read dataset 'orders': {message}"

    def test_a_runtime_failure_is_not_a_read_error(self) -> None:
        error = ExecutionError("service unavailable")

        with pytest.raises(ExecutionError) as excinfo, open_read(Failing(error)):
            pytest.fail("a failed read must not open")

        assert excinfo.value is error

    def test_holds_the_read_until_the_context_exits(self) -> None:
        dataset = SQLiteDataset(pa.table({"n": [1, 2]}))

        with open_read(dataset, lambda schema: SqlQuery('"n" > 1')) as relation:
            assert dataset.relation.held is True
            assert relation.source.text == '(SELECT * FROM "data" WHERE "n" > 1)'
        assert dataset.relation.held is False
