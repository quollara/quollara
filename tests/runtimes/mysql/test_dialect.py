import math
from datetime import UTC, time

import pyarrow as pa
import pytest

from quollara.core.sql import SqlParameter
from quollara.runtimes._sql.compiler import UnsupportedSqlError
from quollara.runtimes.mysql._dialect import MySQLDialect


class TestMySQLDialect:
    def test_quotes_names_as_ansi_quotes_reads_them(self) -> None:
        assert MySQLDialect().quote('Licence "No."') == '"Licence ""No."""'

    @pytest.mark.parametrize(
        ("value", "dtype", "cast"),
        [
            (5, pa.int64(), "SIGNED"),
            (2**63, pa.int64(), "DECIMAL(65,0)"),
            (1.5, pa.float64(), "DOUBLE"),
        ],
    )
    def test_casts_every_literal_from_text(
        self, value: object, dtype: pa.DataType, cast: str
    ) -> None:
        literal = MySQLDialect().literal(SqlParameter("p0", value, dtype))  # type: ignore[arg-type]

        assert literal == f"CAST(\x01p0\x01 AS {cast})"

    @pytest.mark.parametrize(
        ("value", "dtype", "message"),
        [
            (math.inf, pa.float64(), "no NaN or infinity"),
            (time(5, tzinfo=UTC), pa.time64("us"), "no UTC offset"),
            (b"x", pa.binary(), "cannot hold the literal type binary"),
        ],
    )
    def test_refuses_a_literal_it_cannot_hold(
        self, value: object, dtype: pa.DataType, message: str
    ) -> None:
        with pytest.raises(UnsupportedSqlError, match=message):
            MySQLDialect().literal(SqlParameter("p0", value, dtype))  # type: ignore[arg-type]
