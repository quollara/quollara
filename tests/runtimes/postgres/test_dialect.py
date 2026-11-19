from datetime import datetime

import pyarrow as pa
import pytest

from quollara.core.sql import SqlParameter
from quollara.runtimes._sql.compiler import UnsupportedSqlError
from quollara.runtimes.postgres._dialect import PostgreSQLDialect


class TestPostgreSQLDialect:
    def test_quotes_names_exactly(self) -> None:
        assert PostgreSQLDialect().quote('Licence "No."') == '"Licence ""No."""'

    def test_casts_every_literal_from_text(self) -> None:
        literal = PostgreSQLDialect().literal(SqlParameter("p0", 5, pa.int64()))

        assert literal == "CAST(CAST(\x01p0\x01 AS text) AS bigint)"

    @pytest.mark.parametrize(
        ("value", "dtype", "message"),
        [
            ("a\x00b", pa.string(), "cannot hold NUL"),
            (datetime(2026, 11, 12), pa.timestamp("us", "UTC"), "needs a time zone"),
            (b"x", pa.binary(), "cannot hold the literal type binary"),
        ],
    )
    def test_refuses_a_literal_it_cannot_hold(
        self, value: object, dtype: pa.DataType, message: str
    ) -> None:
        with pytest.raises(UnsupportedSqlError, match=message):
            PostgreSQLDialect().literal(SqlParameter("p0", value, dtype))  # type: ignore[arg-type]
