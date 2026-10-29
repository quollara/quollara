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
        "error",
        [SourceError("table not found"), ExecutionError("service unavailable")],
        ids=["source error", "runtime error"],
    )
    def test_a_quollara_error_is_raised_unchanged(self, error: Exception) -> None:
        with pytest.raises(type(error)) as excinfo, open_read(Failing(error)):
            pytest.fail("a failed read must not open")

        assert excinfo.value is error

    def test_an_unexpected_error_names_only_who_raised_what(self) -> None:
        error = KeyError("token")

        with pytest.raises(SourceError) as excinfo, open_read(Failing(error)):
            pytest.fail("a failed read must not open")

        assert str(excinfo.value) == "Failing raised KeyError"
        assert excinfo.value.__cause__ is error

    def test_holds_the_read_until_the_context_exits(self) -> None:
        dataset = SQLiteDataset(pa.table({"n": [1, 2]}))

        with open_read(dataset, lambda schema: SqlQuery('"n" > 1')) as relation:
            assert dataset.relation.held is True
            assert relation.source.text == '(SELECT * FROM "data" WHERE "n" > 1)'
        assert dataset.relation.held is False
