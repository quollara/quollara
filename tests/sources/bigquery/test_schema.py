from typing import Any

import pyarrow as pa
import pytest

from quollara.core.arrow import field_type_name
from quollara.sources.bigquery._schema import declared_schema


class TestDeclaredSchema:
    @pytest.mark.parametrize(
        ("kind", "expected"),
        [
            ("STRING", pa.string()),
            ("BYTES", pa.binary()),
            ("INT64", pa.int64()),
            ("INTEGER", pa.int64()),
            ("FLOAT64", pa.float64()),
            ("FLOAT", pa.float64()),
            ("BOOL", pa.bool_()),
            ("BOOLEAN", pa.bool_()),
            ("DATE", pa.date32()),
            ("TIME", pa.time64("us")),
            ("TIMESTAMP", pa.timestamp("us", tz="UTC")),
            ("DATETIME", pa.timestamp("us")),
        ],
    )
    def test_scalar_types_keep_their_logical_family(
        self, kind: str, expected: pa.DataType
    ) -> None:
        assert (
            declared_schema([{"name": "x", "type": kind}]).field("x").type == expected
        )

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            (
                {"type": "NUMERIC", "precision": "10", "scale": "2"},
                pa.decimal128(10, 2),
            ),
            ({"type": "NUMERIC"}, pa.decimal128(38, 9)),
            ({"type": "NUMERIC", "precision": "10"}, pa.decimal128(10, 0)),
            (
                {"type": "BIGNUMERIC", "precision": "20", "scale": "15"},
                pa.decimal128(20, 15),
            ),
            (
                {"type": "BIGNUMERIC", "precision": "76", "scale": "38"},
                pa.decimal256(76, 38),
            ),
        ],
    )
    def test_decimal_constraints_are_not_inferred_from_values(
        self, field: dict[str, Any], expected: pa.DataType
    ) -> None:
        assert declared_schema([{"name": "x", **field}]).field("x").type == expected

    def test_nested_and_repeated_fields_keep_nullability(self) -> None:
        schema = declared_schema(
            [
                {
                    "name": "items",
                    "type": "RECORD",
                    "mode": "REPEATED",
                    "fields": [
                        {"name": "code", "type": "STRING", "mode": "REQUIRED"},
                    ],
                },
            ]
        )
        assert schema.field("items").nullable is False
        assert schema.field("items").type == pa.list_(
            pa.struct([pa.field("code", pa.string(), nullable=False)])
        )

    @pytest.mark.parametrize(
        "kind", ["GEOGRAPHY", "INTERVAL", "BIGNUMERIC", "FUTURE_TYPE"]
    )
    def test_unrepresentable_types_carry_an_explicit_reason(self, kind: str) -> None:
        field = declared_schema([{"name": "x", "type": kind}]).field("x")
        assert field.metadata is not None
        assert kind.encode() in field.metadata[b"quollara:unsupported"]
        assert field_type_name(field) == f"unsupported: {kind}"

    def test_json_is_read_as_json(self) -> None:
        field = declared_schema([{"name": "payload", "type": "JSON"}]).field("payload")
        assert field.type == pa.json_()
        assert field.metadata is None

    def test_nested_unsupported_types_mark_the_containing_column(self) -> None:
        field = declared_schema(
            [
                {
                    "name": "records",
                    "type": "RECORD",
                    "mode": "REPEATED",
                    "fields": [
                        {
                            "name": "payload",
                            "type": "RECORD",
                            "fields": [{"name": "value", "type": "GEOGRAPHY"}],
                        }
                    ],
                }
            ]
        ).field("records")
        assert field.metadata is not None
        assert b"GEOGRAPHY" in field.metadata[b"quollara:unsupported"]

    def test_repeated_unsupported_values_keep_element_metadata(self) -> None:
        field = declared_schema(
            [{"name": "items", "type": "GEOGRAPHY", "mode": "REPEATED"}]
        ).field("items")
        metadata = field.type.value_field.metadata
        assert metadata is not None
        assert b"GEOGRAPHY" in metadata[b"quollara:unsupported"]
