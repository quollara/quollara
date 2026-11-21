from datetime import UTC, datetime, time, timedelta, timezone
from decimal import Decimal

import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.sql import SqlParameter, SqlQuery
from quollara.runtimes._sql.compiler import SqlCompiler, UnsupportedSqlError
from quollara.runtimes.bigquery._dialect import BigQueryDialect


class TestBigQueryDialect:
    @pytest.mark.parametrize(
        ("dtype", "uses_is_nan"), [(pa.float64(), True), (pa.string(), False)]
    )
    def test_nan_policy_uses_is_nan_only_for_float_operands(
        self, dtype: pa.DataType, uses_is_nan: bool
    ) -> None:
        compiler = SqlCompiler(
            BigQueryDialect(), pa.schema([("x", dtype)]), SqlQuery("`t`"), ("id",)
        )
        query = compiler.metric(
            ir.count_where(ir.IsNull(ir.col("x"), nan_is_missing=True))
        )
        assert "IS NULL" in query.text
        assert ("IS_NAN(" in query.text) is uses_is_nan

    def test_time_offsets_are_not_silently_discarded(self) -> None:
        with pytest.raises(UnsupportedSqlError, match="UTC offset"):
            BigQueryDialect().literal(
                SqlParameter("p", time(12, tzinfo=UTC), pa.time64("us"))
            )

    def test_identifiers_are_quoted_as_identifiers(self) -> None:
        dialect = BigQueryDialect()
        assert dialect.quote("select") == "`select`"
        assert dialect.quote("a`b\\c") == "`a\\`b\\\\c`"

    def test_literal_values_cannot_change_query_structure(self) -> None:
        value = "O'Reilly'); DROP TABLE customers; --"
        compiler = SqlCompiler(
            BigQueryDialect(),
            pa.schema([("select", pa.string())]),
            SqlQuery("`_SESSION.data`"),
            ("id",),
        )
        query = compiler.metric(ir.count_where(ir.col("select").eq(value)))
        assert value not in query.text
        assert [parameter.value for parameter in query.parameters] == [value]
        assert "@p0" in query.text
        assert "`select`" in query.text

    def test_a_mean_scales_by_an_aggregate_not_a_window_over_every_row(
        self,
    ) -> None:
        # An unpartitioned window gathers every row on one BigQuery worker.
        compiler = SqlCompiler(
            BigQueryDialect(),
            pa.schema([("x", pa.float64())]),
            SqlQuery("`t`"),
            ("id",),
        )
        query = compiler.metric(ir.mean(ir.col("x")))
        assert "OVER ()" not in query.text
        assert "CROSS JOIN" in query.text

    @pytest.mark.parametrize(
        "dtype", [pa.decimal256(76, 38), pa.decimal128(38, 0), pa.decimal128(20, 15)]
    )
    def test_exact_decimal_parameters_keep_their_transport_type(
        self, dtype: pa.DataType
    ) -> None:
        parameter = SqlParameter("p7", Decimal("1"), dtype)
        assert BigQueryDialect().literal(parameter) == "@p7"

    @pytest.mark.parametrize(
        "dtype",
        [
            pa.decimal256(76, 0),
            pa.decimal256(76, 39),
            pa.decimal128(10, -1),
            pa.duration("us"),
        ],
    )
    def test_unrepresentable_parameter_types_fail_explicitly(
        self, dtype: pa.DataType
    ) -> None:
        with pytest.raises(UnsupportedSqlError):
            BigQueryDialect().literal(SqlParameter("p", 1, dtype))

    def test_zoned_time_outside_utc_calendar_is_an_explicit_error(self) -> None:
        timestamp = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5)))
        with pytest.raises(UnsupportedSqlError, match="timestamp in UTC"):
            BigQueryDialect().literal(
                SqlParameter("p", timestamp, pa.timestamp("us", tz="+05:00"))
            )
