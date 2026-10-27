from datetime import datetime, timedelta, timezone

import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.sql import SqlParameter, SqlQuery
from quollara.runtimes._sql.compiler import SqlCompiler, UnsupportedSqlError
from quollara.runtimes.spark._dialect import SparkDialect


class TestSparkDialect:
    def test_identifiers_and_values_cannot_change_query_structure(self) -> None:
        value = "'); DROP TABLE customers; --"
        dialect = SparkDialect()
        assert dialect.quote("a.b`c") == "`a.b``c`"
        query = SqlCompiler(
            dialect, pa.schema([("a.b`c", pa.string())]), SqlQuery("`data`"), ("id",)
        ).metric(ir.count_where(ir.col("a.b`c").eq(value)))
        assert value not in query.text
        assert [p.value for p in query.parameters] == [value]
        assert "`a.b``c`" in query.text

    @pytest.mark.parametrize(
        "dtype", [pa.decimal256(76, 0), pa.time64("us"), pa.duration("us")]
    )
    def test_unrepresentable_parameters_fail_explicitly(
        self, dtype: pa.DataType
    ) -> None:
        with pytest.raises(UnsupportedSqlError):
            SparkDialect().literal(SqlParameter("p", 1, dtype))

    def test_zoned_time_outside_utc_calendar_is_an_explicit_error(self) -> None:
        value = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5)))
        with pytest.raises(UnsupportedSqlError, match="timestamp in UTC"):
            SparkDialect().literal(
                SqlParameter("p", value, pa.timestamp("us", tz="+05:00"))
            )

    def test_timestamp_types_do_not_depend_on_session_defaults(self) -> None:
        from datetime import UTC, datetime

        aware = SqlParameter(
            "p", datetime(2024, 1, 1, tzinfo=UTC), pa.timestamp("us", tz="UTC")
        )
        naive = SqlParameter("p", datetime(2024, 1, 1), pa.timestamp("us"))
        assert SparkDialect().literal(aware) == "CAST(:p AS TIMESTAMP_LTZ)"
        assert SparkDialect().literal(naive) == "CAST(:p AS TIMESTAMP_NTZ)"
