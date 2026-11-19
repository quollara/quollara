import pytest

import quollara as qa
from quollara.sources import MySQL, MySQLTable


class TestMySQL:
    def test_describes_a_table_without_connecting(self) -> None:
        table = MySQL("mysql://checks@no-such-host.invalid/sales").table(
            "orders", order_by=["id"]
        )

        assert isinstance(table, MySQLTable)
        assert (table.name, table.database, table.order_by) == (
            "sales.orders",
            "sales",
            ("id",),
        )
        assert table.delivery_kind == "table"
        assert table.dialect == "mysql"

    def test_a_table_can_name_its_own_database(self) -> None:
        table = MySQL().table("orders", database="archive")

        assert table.database == "archive"

    def test_never_shows_its_url(self) -> None:
        assert "secret" not in repr(MySQL("mysql://checks:secret@db/sales"))

    @pytest.mark.parametrize(
        ("kwargs", "error", "message"),
        [
            ({"url": "x", "connect": lambda: None}, ValueError, "not both"),
            ({"url": "postgresql://db/sales"}, ValueError, "mysql:// URL"),
            ({"connect": "mysql://"}, TypeError, "new pymysql connection"),
            ({"timeout": 0}, ValueError, "positive integer"),
        ],
    )
    def test_refuses_settings_it_cannot_use(
        self, kwargs: dict[str, object], error: type, message: str
    ) -> None:
        with pytest.raises(error, match=message):
            MySQL(**kwargs)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("kwargs", "error", "message"),
        [
            ({"table": "t"}, ValueError, "give the table's database"),
            ({"table": "", "database": "d"}, ValueError, "1 to 64 characters"),
            ({"table": "x" * 65, "database": "d"}, ValueError, "1 to 64"),
            ({"table": "t", "database": "d", "name": ""}, ValueError, "non-empty"),
            ({"table": "t", "database": "d", "order_by": "id"}, TypeError, "sequence"),
        ],
    )
    def test_refuses_names_it_cannot_use(
        self, kwargs: dict[str, object], error: type, message: str
    ) -> None:
        with pytest.raises(error, match=message):
            MySQL().table(**kwargs)  # type: ignore[arg-type]

    def test_a_suite_accepts_its_table_deliveries(self) -> None:
        suite = qa.Suite(
            "orders",
            dataset=MySQL("mysql://db/sales").table("orders"),
            delivery=qa.Delivery(availability=qa.delivery.Table()),
            checks=[],
        )

        assert suite.delivery is not None
