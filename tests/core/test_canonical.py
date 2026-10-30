import dataclasses
import json
import struct
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pyarrow as pa
import pytest
from jsonschema import Draft202012Validator

from quollara.core import ir
from quollara.core._canonical import NODES, dumps, encode, schema
from quollara.core.errors import SuiteDefinitionError
from quollara.core.record import schema as record_schema
from quollara.core.result import Severity


class TestEncode:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (None, {"type": "null"}),
            (True, {"type": "boolean", "value": True}),
            (2**80, {"type": "integer", "value": "1208925819614629174706176"}),
            (1.0, {"type": "float64", "bits": "3ff0000000000000"}),
            (-0.0, {"type": "float64", "bits": "8000000000000000"}),
            (float("inf"), {"type": "float64", "bits": "7ff0000000000000"}),
            (
                struct.unpack(">d", bytes.fromhex("7ff8000000000042"))[0],
                {"type": "float64", "bits": "7ff8000000000042"},
            ),
            (Decimal("100.00"), {"type": "decimal", "value": "100.00"}),
            ("café", {"type": "string", "value": "café"}),
            (b"\x00\xff", {"type": "bytes", "hex": "00ff"}),
            (date(2025, 1, 2), {"type": "date", "value": "2025-01-02"}),
            (
                time(1, 2, 3, fold=1),
                {"type": "time", "value": "01:02:03", "fold": 1, "zone": None},
            ),
            (
                timedelta(days=-1, microseconds=2),
                {"type": "duration", "days": -1, "seconds": 0, "microseconds": 2},
            ),
            (
                Severity.WARN,
                {
                    "type": "enum",
                    "class": "quollara.core.result.Severity",
                    "value": {"type": "string", "value": "warn"},
                },
            ),
        ],
    )
    def test_keeps_exact_scalar_identity(self, value: Any, expected: Any) -> None:
        assert encode(value) == expected
        json.dumps(encode(value), allow_nan=False)

    def test_keeps_zone_identity_and_fold(self) -> None:
        value = datetime(2025, 11, 2, 1, 30, fold=1, tzinfo=ZoneInfo("America/Toronto"))
        assert encode(value) == {
            "type": "datetime",
            "value": "2025-11-02T01:30:00-05:00",
            "fold": 1,
            "zone": {"kind": "zoneinfo", "key": "America/Toronto"},
        }
        assert encode(datetime(2025, 1, 2, tzinfo=UTC))["zone"] == {
            "kind": "offset",
            "offset": {"type": "duration", "days": 0, "seconds": 0, "microseconds": 0},
            "name": "UTC",
        }
        assert (
            encode(time(1, tzinfo=timezone(timedelta(hours=1), "custom")))["zone"][
                "name"
            ]
            == "custom"
        )

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (pa.int64(), {"name": "int64"}),
            (
                pa.decimal128(20, 3),
                {"name": "decimal", "bits": 128, "precision": 20, "scale": 3},
            ),
            (
                pa.timestamp("us", "UTC"),
                {"name": "timestamp", "unit": "us", "timezone": "UTC"},
            ),
            (pa.time64("us"), {"name": "time", "bits": 64, "unit": "us"}),
            (pa.duration("ns"), {"name": "duration", "bits": 64, "unit": "ns"}),
        ],
    )
    def test_records_arrow_types_structurally(
        self, value: pa.DataType, expected: dict[str, Any]
    ) -> None:
        assert encode(value) == {"type": "arrow", "value": expected}

    def test_keeps_container_kind_and_user_mapping_order(self) -> None:
        assert (
            len({dumps(encode(v)) for v in ([1, 2], (1, 2), {1, 2}, frozenset([1, 2]))})
            == 4
        )
        assert encode({"b", "a"})["items"] == [
            {"type": "string", "value": "a"},
            {"type": "string", "value": "b"},
        ]
        assert encode({"a": 1, "b": 2}) != encode({"b": 2, "a": 1})
        shared = [1]
        assert encode([shared, shared])["items"][0] == encode([1])

    @pytest.mark.parametrize("value", [pa.list_(pa.int64()), "\ud800", object()])
    def test_refuses_unsupported_values(self, value: Any) -> None:
        with pytest.raises(SuiteDefinitionError, match="field"):
            encode(value)

    def test_refuses_nonstandard_timezones_and_unclosed_elements(self) -> None:
        class CustomZone(tzinfo):
            def utcoffset(self, dt: datetime | None) -> timedelta:
                return timedelta(0)

            def dst(self, dt: datetime | None) -> timedelta:
                return timedelta(0)

            def tzname(self, dt: datetime | None) -> str:
                return "custom"

        with pytest.raises(SuiteDefinitionError, match="timezone"):
            encode(time(1, tzinfo=CustomZone()))
        with pytest.raises(SuiteDefinitionError, match="unclosed"):
            encode(ir.Element(binding=object()))

    def test_covers_every_concrete_ir_node_and_pins_effective_defaults(self) -> None:
        x = ir.col("x")
        roots = [
            x,
            x.field("name"),
            x.list_len(),
            x.list_get(-1),
            x.list_all(lambda e: e.gt(0)),
            x.list_any(lambda e: e.gt(0)),
            x.is_null(),
            ~x.is_null(),
            x.gt(0) & x.lt(5),
            x.gt(0) | x.lt(5),
            ir.lit(1),
            x.gt(0),
            x.near(1.0, within=0.1),
            x.is_in([1, 2]),
            x.between(1, 5),
            x.matches("a"),
            x.str_len(),
            x.is_valid_date(),
            x.add(1),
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
        seen = {type(node) for root in roots for node in ir.walk(root)}
        concrete = {
            value
            for value in vars(ir).values()
            if isinstance(value, type)
            and value not in (ir.Expr, ir.Agg)
            and issubclass(value, (ir.Expr, ir.Agg))
            and dataclasses.is_dataclass(value)
        }
        assert seen == concrete == set(NODES)
        validator = Draft202012Validator(
            {"$ref": "#/$defs/canonical_value", "$defs": schema()["$defs"]}
        )
        for root in roots:
            validator.validate(encode(root))
        defaults = {
            kind.__name__: {
                f.name: f.default
                for f in dataclasses.fields(kind)
                if f.default is not dataclasses.MISSING
            }
            for kind in concrete
        }
        defaults = {kind: fields for kind, fields in defaults.items() if fields}
        assert (
            defaults
            == {
                1: {
                    "Element": {"depth": 0, "binding": None},
                    "IsValidDate": {"format": "%Y-%m-%d"},
                    "Parse": {"exact": False},
                }
            }[ir.REVISION]
        )


class TestDumps:
    def test_sorts_object_keys_and_preserves_unicode_and_array_order(self) -> None:
        assert dumps({"z": [2, 1], "a": "café"}) == '{"a":"café","z":[2,1]}'
        with pytest.raises(ValueError, match="JSON compliant"):
            dumps(float("nan"))


class TestSchema:
    def test_generated_definition_vocabulary_matches_the_published_contract(
        self,
    ) -> None:
        generated, published = schema(), record_schema()
        Draft202012Validator.check_schema(generated)
        assert generated["$defs"] == {
            k: v for k, v in published["$defs"].items() if k.startswith("canonical_")
        }
        assert {
            k: v for k, v in generated.items() if k not in ("$schema", "$defs")
        } == published["properties"]["definitions"]["items"]
