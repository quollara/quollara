import pytest

import quollara as qa
from quollara.sources import PostgreSQL, PostgreSQLTable


class TestPostgreSQL:
    def test_describes_a_table_without_connecting(self) -> None:
        table = PostgreSQL("postgresql://checks@no-such-host.invalid/sales").table(
            "orders", schema="Sales", order_by=["id"]
        )

        assert isinstance(table, PostgreSQLTable)
        assert (table.name, table.schema_name, table.order_by) == (
            "Sales.orders",
            "Sales",
            ("id",),
        )
        assert table.delivery_kind == "table"
        assert table.dialect == "postgres"

    def test_never_shows_its_connection_string(self) -> None:
        source = PostgreSQL("postgresql://checks:secret@db/sales")

        assert "secret" not in repr(source)

    @pytest.mark.parametrize(
        ("kwargs", "error", "message"),
        [
            ({"conninfo": "x", "connect": lambda: None}, ValueError, "not both"),
            ({"connect": "postgresql://"}, TypeError, "new psycopg connection"),
            ({"timeout": 0}, ValueError, "positive integer"),
            ({"timeout": True}, ValueError, "positive integer"),
        ],
    )
    def test_refuses_settings_it_cannot_use(
        self, kwargs: dict[str, object], error: type, message: str
    ) -> None:
        with pytest.raises(error, match=message):
            PostgreSQL(**kwargs)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("kwargs", "error"),
        [
            ({"table": ""}, ValueError),
            ({"table": "a\x00b"}, ValueError),
            ({"table": "t", "schema": ""}, ValueError),
            ({"table": "t", "name": ""}, ValueError),
            ({"table": "t", "order_by": "id"}, TypeError),
        ],
    )
    def test_refuses_names_it_cannot_use(
        self, kwargs: dict[str, object], error: type
    ) -> None:
        with pytest.raises(error):
            PostgreSQL().table(**kwargs)  # type: ignore[arg-type]

    def test_a_suite_accepts_its_table_deliveries(self) -> None:
        suite = qa.Suite(
            "orders",
            dataset=PostgreSQL().table("orders"),
            delivery=qa.Delivery(availability=qa.delivery.Table()),
            checks=[],
        )

        assert suite.delivery is not None
