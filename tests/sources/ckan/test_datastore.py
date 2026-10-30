import json
from datetime import UTC, date, datetime, time
from decimal import Decimal

import pyarrow as pa
import pytest
from support.ckan import FakeCkanPortal
from support.datasets import typed

from quollara.formats import Csv
from quollara.sources import Ckan


def numeric_table(ckan_portal: FakeCkanPortal, *values: str | None) -> Ckan:
    """A table whose one column the portal declares numeric, written as given."""
    ckan_portal.add_table(
        "amounts",
        "table-2",
        name="Amounts",
        fields=[("amount", "numeric")],
        rows=[(value,) for value in values],
    )
    return Ckan(ckan_portal.url)


class TestCkanDatastore:
    def test_every_ckan_type_maps_to_an_arrow_type(
        self, ckan_portal: FakeCkanPortal
    ) -> None:
        columns = [
            ("whole", "int8", 7, pa.int64()),
            ("decimal", "numeric", 12.5, pa.float64()),
            ("ratio", "float8", 0.25, pa.float64()),
            ("flag", "bool", True, pa.bool_()),
            ("day", "date", date(2026, 10, 17), pa.date32()),
            ("moment", "timestamp", datetime(2026, 10, 17, 6, 11), pa.timestamp("us")),
            (
                "instant",
                "timestamptz",
                datetime(2026, 10, 17, 6, 11, tzinfo=UTC),
                pa.timestamp("us", tz="UTC"),
            ),
            ("clock", "time", time(14, 30), pa.time64("us")),
            ("code", "text", "01234", pa.string()),
            ("tags", "_text", "{a,b}", pa.string()),
            ("shape", "geometry", "POINT(1 2)", pa.string()),
        ]
        ckan_portal.add_table(
            "types",
            "table-2",
            name="Types",
            fields=[(name, ckan_type) for name, ckan_type, _, _ in columns],
            rows=[tuple(value for _, _, value, _ in columns)],
        )

        snapshot = Ckan(ckan_portal.url).resource("table-2").snapshot()
        table = typed(snapshot)

        assert [(f.name, f.type) for f in snapshot.schema] == [
            (name, arrow_type) for name, _, _, arrow_type in columns
        ]
        assert table.to_pylist() == [{name: value for name, _, value, _ in columns}]

    def test_declared_types_can_be_replaced(self, portal: Ckan) -> None:
        resource = portal.resource("table-1", schema={"Ward": pa.string()})

        snapshot = resource.snapshot()
        assert "Ward" not in snapshot.declared
        assert snapshot.table.column("Ward").to_pylist() == ["5", None]

    def test_numeric_values_that_float64_holds_exactly_are_read_as_float64(
        self,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        # 15 digits or fewer always read back; longer ones do when a double
        # printed them. NaN and infinity are float64 values too.
        written = ["12.50", "-0", "123456789012345", "0.30000000000000004", "1e5"]
        portal = numeric_table(ckan_portal, *written, "NaN", "Infinity", None)

        snapshot = portal.resource("table-2").snapshot()

        assert snapshot.declared["amount"].exact
        column = typed(snapshot).column("amount")
        assert column.type == pa.float64()
        assert column.to_pylist()[:5] == [float(value) for value in written]
        assert str(column.to_pylist()[5]) == "nan"
        assert column.to_pylist()[6:] == [float("inf"), None]
        assert json.loads(snapshot.info.details["schema"]) == {
            "_id": "int64",
            "amount": "double",
        }

    @pytest.mark.parametrize(
        "value",
        ["9007199254740993", "0.12345678901234567", "0.30000000000000001", "1e400"],
    )
    def test_a_numeric_value_float64_would_round_is_invalid(
        self, ckan_portal: FakeCkanPortal, value: str
    ) -> None:
        portal = numeric_table(ckan_portal, "9007199254740992", value)

        snapshot = portal.resource("table-2").snapshot()

        declared = snapshot.declared["amount"]
        assert (declared.type, declared.exact) == (pa.float64(), True)
        assert declared.helps is not None
        assert "pa.decimal128 with enough digits" in declared.helps
        assert snapshot.table.column("amount").to_pylist() == [
            "9007199254740992",
            value,
        ]
        assert typed(snapshot).column("amount").to_pylist() == [
            9007199254740992.0,
            None,
        ]

    @pytest.mark.parametrize(
        ("declared", "expected"),
        [
            (
                pa.decimal128(20, 0),
                [Decimal(9007199254740992), Decimal(9007199254740993)],
            ),
            (pa.string(), ["9007199254740992", "9007199254740993"]),
            (pa.float64(), [9007199254740992.0, 9007199254740992.0]),
        ],
        ids=["decimal", "text", "float64_accepts_the_rounding"],
    )
    def test_a_declared_type_for_a_numeric_column_is_used_as_declared(
        self, ckan_portal: FakeCkanPortal, declared: pa.DataType, expected: list[object]
    ) -> None:
        portal = numeric_table(ckan_portal, "9007199254740992", "9007199254740993")

        snapshot = portal.resource("table-2", schema={"amount": declared}).snapshot()
        table = typed(snapshot)

        assert table.column("amount").type == declared
        assert table.column("amount").to_pylist() == expected

    def test_an_explicit_reader_reads_a_numeric_column_its_own_way(
        self,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        portal = numeric_table(ckan_portal, "9007199254740993")

        table = portal.resource("table-2", format=Csv()).snapshot().table

        assert table.column("amount").to_pylist() == ["9007199254740993"]

    def test_a_numeric_value_that_is_not_a_number_is_invalid(
        self,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        portal = numeric_table(ckan_portal, "12", "twelve")

        snapshot = portal.resource("table-2").snapshot()

        assert snapshot.table.column("amount").to_pylist() == ["12", "twelve"]
        assert typed(snapshot).column("amount").to_pylist() == [12.0, None]
