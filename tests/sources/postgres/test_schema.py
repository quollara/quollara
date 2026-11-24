import pyarrow as pa
import pytest

from quollara.core.arrow import field_type_name
from quollara.sources.postgres._schema import declared_schema


def column(kind: str, typmod: int = -1, nullable: bool = True) -> dict[str, object]:
    return {"name": "c", "type": kind, "typmod": typmod, "nullable": nullable}


def numeric(precision: int, scale: int) -> int:
    return ((precision << 16) | (scale & 0xFFFF)) + 4


class TestDeclaredSchema:
    @pytest.mark.parametrize(
        ("kind", "typmod", "expected"),
        [
            ("bool", -1, pa.bool_()),
            ("int2", -1, pa.int16()),
            ("int4", -1, pa.int32()),
            ("int8", -1, pa.int64()),
            ("float4", -1, pa.float32()),
            ("float8", -1, pa.float64()),
            ("text", -1, pa.string()),
            ("varchar", 24, pa.string()),
            ("uuid", -1, pa.string()),
            ("bytea", -1, pa.binary()),
            ("date", -1, pa.date32()),
            ("timestamp", 6, pa.timestamp("us")),
            ("timestamptz", 6, pa.timestamp("us", "UTC")),
            ("time", 6, pa.time64("us")),
            ("json", -1, pa.json_()),
            ("jsonb", -1, pa.json_()),
            ("numeric", numeric(10, 2), pa.decimal128(10, 2)),
            ("numeric", numeric(38, 0), pa.decimal128(38, 0)),
        ],
    )
    def test_maps_each_type_exactly(
        self, kind: str, typmod: int, expected: pa.DataType
    ) -> None:
        field = declared_schema([column(kind, typmod)]).field("c")

        assert field.type == expected
        assert field.metadata is None

    @pytest.mark.parametrize(
        ("kind", "typmod", "reason"),
        [
            ("numeric", -1, "numeric without a precision of at most 38 digits"),
            ("numeric", numeric(39, 0), "numeric without a precision"),
            ("numeric", numeric(5, -2), "numeric without a precision"),
            ("bpchar", 14, "character(n), whose values are padded with spaces"),
            ("_int4", -1, "int4[]"),
            ("user-defined mood", -1, "user-defined mood"),
        ],
    )
    def test_marks_a_type_it_cannot_read_with_the_reason(
        self, kind: str, typmod: int, reason: str
    ) -> None:
        field = declared_schema([column(kind, typmod)]).field("c")

        assert field.metadata is not None
        said = field.metadata[b"quollara:unsupported"].decode()
        assert said.startswith("postgres column 'c' has type ")
        assert reason in said

    @pytest.mark.parametrize(
        ("kind", "typmod", "named"),
        [
            ("_int4", -1, "unsupported: int4[]"),
            ("bpchar", 14, "unsupported: character"),
            ("numeric", -1, "unsupported: numeric"),
            ("user-defined mood", -1, "unsupported: user-defined mood"),
        ],
    )
    def test_names_a_type_it_cannot_read_as_postgres_does(
        self, kind: str, typmod: int, named: str
    ) -> None:
        field = declared_schema([column(kind, typmod)]).field("c")

        assert field_type_name(field) == named

    def test_keeps_order_and_nullability(self) -> None:
        schema = declared_schema(
            [
                {"name": "b", "type": "int8", "typmod": -1, "nullable": False},
                {"name": "a", "type": "text", "typmod": -1, "nullable": True},
            ]
        )

        assert schema.names == ["b", "a"]
        assert [f.nullable for f in schema] == [False, True]
