from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.sql import SqlParameter, SqlQuery
from quollara.runtimes._sql.compiler import SqlCompiler, UnsupportedSqlError
from quollara.runtimes.sqlserver._dialect import SQLServerDialect


class TestSQLServerDialect:
    def test_invalid_unicode_literals_fail_before_transport(self) -> None:
        with pytest.raises(UnsupportedSqlError, match="invalid Unicode"):
            SQLServerDialect().literal(SqlParameter("p", "\ud800", pa.string()))

    def test_identifiers_and_values_cannot_change_query_structure(self) -> None:
        dialect = SQLServerDialect()
        value = "'; DROP TABLE anything; --"
        compiler = SqlCompiler(
            dialect, pa.schema([("a]b", pa.string())]), SqlQuery("[#held]"), ("row_id",)
        )
        query = compiler.metric(ir.count_where(ir.col("a]b").eq(value)))
        assert value not in query.text
        assert [p.value for p in query.parameters] == [value]
        assert "@_quollara_p0" in query.text
        assert "[a]]b]" in query.text

    @pytest.mark.parametrize(
        ("value", "kind"),
        [
            (True, "bit"),
            (1, "bigint"),
            (0.1, "float(53)"),
            (Decimal("1.20"), "decimal(3,2)"),
            ("😀\x00 ", "nvarchar(max)"),
            (date(2024, 1, 1), "date"),
            (datetime(2024, 1, 1), "datetime2(6)"),
            (time(12, 30), "time(6)"),
        ],
    )
    def test_parameters_preserve_logical_types(
        self, value: ir.LiteralValue, kind: str
    ) -> None:
        result = SQLServerDialect().literal(
            SqlParameter("p7", value, pa.scalar(value).type)
        )
        assert result == f"CAST(@_quollara_p7 AS {kind})"

    @pytest.mark.parametrize(
        "value",
        [
            float("nan"),
            float("inf"),
            -float("inf"),
            datetime(2024, 1, 1, tzinfo=UTC),
            time(12, tzinfo=UTC),
            timedelta(seconds=1),
            Decimal("1E+40"),
        ],
    )
    def test_unrepresentable_literals_fail_explicitly(
        self, value: ir.LiteralValue
    ) -> None:
        with pytest.raises(UnsupportedSqlError, match="cannot represent"):
            SQLServerDialect().literal(SqlParameter("p", value, pa.scalar(value).type))

    @pytest.mark.parametrize("limit", [None, 0, 3])
    def test_evidence_limits_use_tsql_and_stable_order(self, limit: int | None) -> None:
        compiler = SqlCompiler(
            SQLServerDialect(),
            pa.schema([("x", pa.int64())]),
            SqlQuery("[held]"),
            ("id",),
        )
        query, _ = compiler.failing_rows({"positive": ir.col("x").gt(0)}, {}, limit)
        assert "LIMIT" not in query.text
        assert "TOP" not in query.text
        assert query.text.endswith("ORDER BY [id]")
        numbered = "ROW_NUMBER() OVER (PARTITION BY" in query.text
        assert numbered == (limit is not None)

    def test_rows_are_numbered_even_without_an_order(self) -> None:
        # T-SQL requires ORDER BY in ROW_NUMBER, if only a nominal one.
        compiler = SqlCompiler(
            SQLServerDialect(), pa.schema([("x", pa.int64())]), SqlQuery("[held]")
        )
        query, _ = compiler.failing_rows({"positive": ir.col("x").gt(0)}, {}, 3)
        assert "ORDER BY (SELECT NULL))" in query.text
        assert not query.text.rstrip().endswith("ORDER BY (SELECT NULL)")

    def test_regex_is_not_silently_translated_into_like(self) -> None:
        compiler = SqlCompiler(
            SQLServerDialect(),
            pa.schema([("s", pa.string())]),
            SqlQuery("[#held]"),
            ("id",),
        )
        with pytest.raises(UnsupportedSqlError, match="RegexMatch"):
            compiler.metric(ir.count_where(ir.col("s").matches("a.*")))
