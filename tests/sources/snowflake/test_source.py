import pytest

import quollara as qa
from quollara.sources import Snowflake, SnowflakeTable


class TestSnowflake:
    def test_describes_a_table_without_connecting(self) -> None:
        table = Snowflake("analytics").table(
            "ORDERS", database="SALES", schema="RAW", order_by=["ID"]
        )

        assert isinstance(table, SnowflakeTable)
        assert (table.name, table.database, table.schema) == ("ORDERS", "SALES", "RAW")
        assert table.delivery_kind == "table"
        assert table.dialect == "snowflake"
        assert repr(Snowflake("analytics")) == "Snowflake('analytics')"

    @pytest.mark.parametrize(
        ("kwargs", "error", "message"),
        [
            ({"connection_name": "x", "connect": lambda: None}, ValueError, "not both"),
            ({"connect": "account"}, TypeError, "new Snowflake connection"),
            ({"timeout": -1}, ValueError, "positive integer"),
        ],
    )
    def test_refuses_settings_it_cannot_use(
        self, kwargs: dict[str, object], error: type, message: str
    ) -> None:
        with pytest.raises(error, match=message):
            Snowflake(**kwargs)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("kwargs", "error"),
        [
            ({"table": ""}, ValueError),
            ({"table": "T", "schema": "a\x00"}, ValueError),
            ({"table": "T", "name": ""}, ValueError),
            ({"table": "T", "order_by": "ID"}, TypeError),
        ],
    )
    def test_refuses_names_it_cannot_use(
        self, kwargs: dict[str, object], error: type
    ) -> None:
        with pytest.raises(error):
            Snowflake().table(**kwargs)  # type: ignore[arg-type]

    def test_a_suite_accepts_its_table_deliveries(self) -> None:
        suite = qa.Suite(
            "orders",
            dataset=Snowflake().table("ORDERS"),
            delivery=qa.Delivery(availability=qa.delivery.Table()),
            checks=[],
        )

        assert suite.delivery is not None
