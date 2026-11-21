import dataclasses
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core._canonical import NODES, encode
from quollara.core.definition import canonical_json
from quollara.core.errors import SuiteDefinitionError
from quollara.core.result import Severity


class TestEncode:
    @pytest.mark.parametrize("value", [None, True, 2**80, "café"])
    def test_writes_values_json_keeps_exactly_as_they_are(self, value: Any) -> None:
        assert encode(value, "x") == value

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (0.95, {"float": "0.95"}),
            (-0.0, {"float": "-0.0"}),
            (float("inf"), {"float": "Infinity"}),
            (float("nan"), {"float": "NaN"}),
            (Decimal("100.00"), {"decimal": "100.00"}),
            (date(2025, 1, 2), {"date": "2025-01-02"}),
            (time(1, 2, 3), {"time": "01:02:03"}),
            (datetime(2025, 1, 2, 3, 4, 5), {"datetime": "2025-01-02T03:04:05"}),
            (
                datetime(2025, 1, 2, tzinfo=UTC),
                {"datetime": "2025-01-02T00:00:00+00:00"},
            ),
            (timedelta(days=-1, microseconds=2), {"duration": "-PT86399.999998S"}),
        ],
    )
    def test_tags_values_json_cannot_keep_exactly(
        self, value: Any, expected: Any
    ) -> None:
        assert encode(value, "x") == expected

    def test_keeps_a_named_time_zone(self) -> None:
        zone = ZoneInfo("America/Toronto")
        assert encode(datetime(2025, 11, 2, 1, 30, fold=1, tzinfo=zone), "x") == {
            "datetime": "2025-11-02T01:30:00-05:00",
            "zone": "America/Toronto",
        }
        # A time has no offset in a named zone; the name keeps it apart.
        assert encode(time(1, tzinfo=zone), "x") == {
            "time": "01:00:00",
            "zone": "America/Toronto",
        }

    def test_values_of_different_types_stay_different(self) -> None:
        written = [
            encode(value, "x")
            for value in (100, 100.0, Decimal("100"), "100", {"float": "100.0"})
        ]
        assert len({canonical_json(value) for value in written}) == 5

    def test_writes_an_enum_as_its_value(self) -> None:
        assert encode(Severity.WARN, "x") == "warn"

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (pa.int64(), "int64"),
            (pa.date32(), "date32[day]"),
            (pa.decimal128(20, 3), "decimal128(20, 3)"),
            (pa.timestamp("us", "UTC"), "timestamp[us, tz=UTC]"),
            (pa.list_(pa.int64()), "list<item: int64>"),
        ],
    )
    def test_writes_arrow_types_by_their_names(
        self, value: pa.DataType, expected: str
    ) -> None:
        assert encode(value, "x") == {"arrow": expected}

    def test_writes_containers_as_arrays_and_tagged_objects(self) -> None:
        assert encode([2, 1], "x") == encode((2, 1), "x") == [2, 1]
        assert encode({"b", "a"}, "x") == encode(frozenset("ab"), "x") == ["a", "b"]
        assert encode({"b": 1.5, "a": 2}, "x") == {
            "dict": {"b": {"float": "1.5"}, "a": 2}
        }
        shared = [1]
        assert encode([shared, shared], "x") == [[1], [1]]

    def test_writes_a_node_with_its_fields_and_leaves_defaults_out(self) -> None:
        column = ir.col("quantity")
        assert encode(column.between(1, 5), "x") == {
            "node": "between",
            "operand": {"node": "col", "name": "quantity"},
            "low": {"node": "lit", "value": 1},
            "high": {"node": "lit", "value": 5},
        }
        assert encode(column.is_valid_date(), "x") == {
            "node": "is_valid_date",
            "operand": {"node": "col", "name": "quantity"},
        }

    def test_sorts_the_values_of_a_membership_test(self) -> None:
        column = ir.col("status")
        assert encode(column.is_in(["paid", "open"]), "x") == encode(
            column.is_in(["open", "paid"]), "x"
        )

    @pytest.mark.parametrize(
        ("value", "words"),
        [
            (object(), "x is of type object"),
            (b"\x00", "x is of type bytes"),
            (lambda: 0, "x is of type function"),
            ("\ud800", "x is text that is not valid Unicode"),
            ({1: 2}, "x has a key that is not text"),
            (ir.Element(binding=object()), "x has an element that no list binds"),
        ],
    )
    def test_refuses_what_it_cannot_record_without_quoting_it(
        self, value: Any, words: str
    ) -> None:
        with pytest.raises(SuiteDefinitionError) as raised:
            encode(value, "x")
        assert str(raised.value).startswith(
            f"{words}, which a check's definition cannot record. Use a bool"
        )

    def test_refuses_a_cycle(self) -> None:
        cycle: list[Any] = []
        cycle.append(cycle)
        with pytest.raises(SuiteDefinitionError, match="x\\[\\] contains itself"):
            encode(cycle, "x")

    def test_refuses_a_time_zone_of_another_kind(self) -> None:
        class CustomZone(tzinfo):
            def utcoffset(self, dt: datetime | None) -> timedelta:
                return timedelta(0)

            def dst(self, dt: datetime | None) -> timedelta:
                return timedelta(0)

            def tzname(self, dt: datetime | None) -> str:
                return "custom"

        with pytest.raises(SuiteDefinitionError, match=r"Use zoneinfo\.ZoneInfo"):
            encode(time(1, tzinfo=CustomZone()), "x")

    def test_old_null_predicates_keep_their_encoding_when_nan_is_optional(self) -> None:
        price = ir.col("price")
        original = {"node": "is_null", "operand": {"node": "col", "name": "price"}}
        assert encode(price.is_null(), "x") == original
        assert encode(ir.IsNull(price, nan_is_missing=True), "x") == {
            **original,
            "nan_is_missing": True,
        }

    def test_names_every_ir_node_and_pins_its_defaults(self) -> None:
        x = ir.col("x")
        roots = [
            x.field("name"),
            x.list_len(),
            x.list_get(-1),
            x.list_all(lambda e: e.gt(0)),
            x.list_any(lambda e: e.gt(0)),
            ~x.is_null(),
            x.gt(0) & x.lt(5),
            x.gt(0) | x.lt(5),
            x.near(1.0, within=0.1),
            x.is_in([1, 2]),
            x.between(1, 5),
            x.matches("a"),
            x.str_len(),
            x.is_valid_date(),
            x.add(1),
            x.sub(1),
            x.mul(2),
            x.div(2),
            x.neg(),
            x.abs(),
            x.parse(pa.int64()),
            ir.Fails((x,)),
            ir.CountTrue((x.gt(0),)),
            ir.IsDuplicated((x,)),
            ir.row_count(),
            ir.count(x),
            ir.count_where(x.gt(0)),
            ir.count_invalid(),
            ir.n_unique(x),
            ir.minimum(x),
            ir.maximum(x),
            ir.mean(x),
        ]
        concrete = {
            value
            for value in vars(ir).values()
            if isinstance(value, type)
            and value not in (ir.Expr, ir.Agg)
            and issubclass(value, (ir.Expr, ir.Agg))
            and dataclasses.is_dataclass(value)
        }
        assert {type(node) for root in roots for node in ir.walk(root)} == concrete
        # Renaming a class must never change a version, so names are pinned.
        assert {kind.__name__: name for kind, name in NODES.items()} == {
            "Col": "col",
            "Field": "field",
            "ListLen": "list_len",
            "ListGet": "list_get",
            "Element": "element",
            "ListAll": "list_all",
            "ListAny": "list_any",
            "IsNull": "is_null",
            "Not": "not",
            "And": "and",
            "Or": "or",
            "Lit": "lit",
            "Compare": "compare",
            "Near": "near",
            "IsIn": "is_in",
            "Between": "between",
            "RegexMatch": "regex_match",
            "StrLen": "str_len",
            "IsValidDate": "is_valid_date",
            "Add": "add",
            "Sub": "sub",
            "Mul": "mul",
            "Div": "div",
            "Neg": "neg",
            "Abs": "abs",
            "Parse": "parse",
            "Fails": "fails",
            "CountTrue": "count_true",
            "IsDuplicated": "is_duplicated",
            "RowCount": "row_count",
            "Count": "count",
            "CountWhere": "count_where",
            "CountInvalid": "count_invalid",
            "NUnique": "n_unique",
            "Minimum": "minimum",
            "Maximum": "maximum",
            "Mean": "mean",
        }
        assert set(NODES) == concrete
        for root in roots:
            encode(root, "x")
        # Defaults are left out, so changing one changes meaning silently
        # unless the IR's revision changes too.
        defaults = {
            kind.__name__: {
                f.name: f.default
                for f in dataclasses.fields(kind)
                if f.default is not dataclasses.MISSING
            }
            for kind in concrete
        }
        assert {kind: fields for kind, fields in defaults.items() if fields} == {
            1: {
                # A run gives columns their markers; definitions hold none.
                "Col": {"missing": None},
                "Element": {"depth": 0, "binding": None},
                "IsNull": {"nan_is_missing": False},
                "IsValidDate": {"format": "%Y-%m-%d"},
                # Float rounding alone; type checking fills in the rest.
                "Near": {
                    "within": None,
                    "rounding": (),
                    "unit_roundoff": 0.0,
                    "steps": 0,
                },
                "Parse": {"exact": False},
            }
        }[ir.REVISION]
