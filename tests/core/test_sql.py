from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pyarrow as pa
import pytest
from support.sql import SQLiteDataset

from quollara.core.errors import ExecutionError, SourceError
from quollara.core.sql import SqlQuery, SqlWhere, open_read, unused_identifier


class TestUnusedIdentifier:
    def test_a_free_stem_is_kept(self) -> None:
        assert unused_identifier("_value", ["value", "_values"]) == "_value"

    def test_a_taken_stem_gets_the_smallest_free_number_ignoring_case(
        self,
    ) -> None:
        taken = ["_VALUE", "_Value_2", "_value_4"]

        assert unused_identifier("_value", taken) == "_value_3"

    def test_many_names_from_one_stem_stay_distinct_and_short(self) -> None:
        names: list[str] = []
        for _ in range(1000):
            names.append(unused_identifier("_sql_value", names))

        assert len(set(names)) == 1000
        assert max(map(len, names)) == len("_sql_value_1000")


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
