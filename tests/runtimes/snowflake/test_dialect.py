import pyarrow as pa
import pytest

from quollara.core.sql import SqlParameter
from quollara.runtimes._sql.compiler import UnsupportedSqlError
from quollara.runtimes.snowflake._dialect import SnowflakeDialect


class TestSnowflakeDialect:
    def test_quotes_names_exactly(self) -> None:
        assert SnowflakeDialect().quote('Licence "No."') == '"Licence ""No."""'

    def test_a_missing_truth_is_not_true(self) -> None:
        assert SnowflakeDialect().predicate("x") == "COALESCE(x, FALSE)"

    @pytest.mark.parametrize(
        ("value", "dtype", "message"),
        [
            (10**38, pa.int64(), "at most 38 digits"),
            (b"x", pa.binary(), "cannot hold the literal type binary"),
        ],
    )
    def test_refuses_a_literal_it_cannot_hold(
        self, value: object, dtype: pa.DataType, message: str
    ) -> None:
        with pytest.raises(UnsupportedSqlError, match=message):
            SnowflakeDialect().literal(SqlParameter("p0", value, dtype))  # type: ignore[arg-type]
