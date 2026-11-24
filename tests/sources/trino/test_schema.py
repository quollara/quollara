from typing import Any

import pyarrow as pa
import pytest

from quollara.core.errors import ErrorType, SourceError
from quollara.sources.trino._schema import declared_schema, python_value


class TestDeclaredSchema:
    @pytest.mark.parametrize(
        ("kind", "expected"),
        [
            ("unknown", pa.null()),
            ("boolean", pa.bool_()),
            ("tinyint", pa.int8()),
            ("smallint", pa.int16()),
            ("integer", pa.int32()),
            ("bigint", pa.int64()),
            ("real", pa.float32()),
            ("double", pa.float64()),
            ("varchar", pa.string()),
            ("varchar(42)", pa.string()),
            ("varbinary", pa.binary()),
            ("date", pa.date32()),
            ("decimal(38, 20)", pa.decimal128(38, 20)),
            ("timestamp(6)", pa.timestamp("us")),
            ("timestamp(3) with time zone", pa.timestamp("us", tz="UTC")),
            ("time(6)", pa.time64("us")),
            ("time", pa.time64("us")),
            ("json", pa.json_()),
        ],
    )
    def test_preserves_declared_types(self, kind: str, expected: pa.DataType) -> None:
        field = declared_schema([("x", kind)]).field("x")
        assert field.type == expected
        assert field.nullable
        assert field.metadata == {b"quollara:trino_type": kind.encode()}

    @pytest.mark.parametrize(
        "kind",
        [
            "timestamp(9)",
            "time(12)",
            "time(6) with time zone",
            "char(4)",
            "uuid",
            "ipaddress",
            "map(varchar, bigint)",
            "interval year to month",
            "row(bigint)",
            "row(a bigint, A varchar)",
        ],
    )
    def test_unverified_types_are_marked(self, kind: str) -> None:
        field = declared_schema([("x", kind)]).field("x")
        assert field.metadata is not None
        assert kind.encode() in field.metadata[b"quollara:unsupported"]

    def test_nested_fields_keep_unsupported_siblings_and_literal_names(self) -> None:
        schema = declared_schema(
            [("x", 'array(row("a,b" bigint, "a""b" timestamp(9)))')]
        )
        item = schema.field("x").type.value_field
        assert item.type[0].name == "a,b"
        assert item.type[0].type == pa.int64()
        assert item.type[1].name == 'a"b'
        assert b"quollara:unsupported" in item.metadata
        assert b"quollara:unsupported" in item.type[1].metadata
        assert b"quollara:unsupported" not in item.type[0].metadata

    def test_rejects_case_ambiguous_columns(self) -> None:
        with pytest.raises(SourceError, match="unambiguous") as excinfo:
            declared_schema([("x", "bigint"), ("X", "varchar")])
        assert excinfo.value.error_type == ErrorType.NOT_SUPPORTED


class TestPythonValue:
    @pytest.mark.parametrize("value", [None, [], [(1, [2, None]), None]])
    def test_preserves_nested_containers(self, value: Any) -> None:
        dtype = pa.list_(pa.struct([("x", pa.int64()), ("y", pa.list_(pa.int64()))]))
        expected = (
            None
            if value is None
            else []
            if not value
            else [{"x": 1, "y": [2, None]}, None]
        )
        assert python_value(value, dtype) == expected
