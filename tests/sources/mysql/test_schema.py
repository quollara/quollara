import pyarrow as pa
import pytest

from quollara.core.arrow import field_type_name
from quollara.sources.mysql._schema import declared_schema


def column(
    kind: str, declared: str | None = None, precision: int = 0, scale: int = 0
) -> dict[str, object]:
    return {
        "name": "c",
        "type": kind,
        "column_type": declared or kind,
        "precision": precision,
        "scale": scale,
        "nullable": "YES",
    }


class TestDeclaredSchema:
    @pytest.mark.parametrize(
        ("kind", "declared", "expected"),
        [
            ("tinyint", "tinyint(1)", pa.int16()),
            ("tinyint", "tinyint unsigned", pa.int16()),
            ("smallint", "smallint unsigned", pa.int32()),
            ("int", "int", pa.int32()),
            ("int", "int unsigned", pa.int64()),
            ("bigint", "bigint", pa.int64()),
            ("float", "float", pa.float32()),
            ("double", "double", pa.float64()),
            ("varchar", "varchar(20)", pa.string()),
            ("char", "char(3)", pa.string()),
            ("longtext", "longtext", pa.string()),
            ("varbinary", "varbinary(8)", pa.binary()),
            ("date", "date", pa.date32()),
            ("datetime", "datetime(6)", pa.timestamp("us")),
            ("timestamp", "timestamp(6)", pa.timestamp("us", "UTC")),
            ("json", "json", pa.json_()),
        ],
    )
    def test_maps_each_type_exactly(
        self, kind: str, declared: str, expected: pa.DataType
    ) -> None:
        field = declared_schema([column(kind, declared)]).field("c")

        assert field.type == expected
        assert field.metadata is None

    def test_reads_a_decimal_of_up_to_38_digits(self) -> None:
        wide = {**column("decimal", "decimal(39,0)", 39, 0), "name": "wide"}
        schema = declared_schema([column("decimal", "decimal(10,2)", 10, 2), wide])

        assert schema.field("c").type == pa.decimal128(10, 2)
        assert schema.field("wide").metadata is not None

    @pytest.mark.parametrize(
        ("kind", "declared"),
        [
            ("bigint", "bigint unsigned"),
            ("time", "time(6)"),
            ("year", "year"),
            ("enum", "enum('a','b')"),
            ("geometry", "geometry"),
            ("bit", "bit(1)"),
        ],
    )
    def test_marks_a_type_it_cannot_read_with_the_reason(
        self, kind: str, declared: str
    ) -> None:
        field = declared_schema([column(kind, declared)]).field("c")

        assert field.metadata is not None
        assert field.metadata[b"quollara:unsupported"].decode() == (
            f"mysql column 'c' has type {declared}, which Quollara cannot read exactly"
        )
        assert field_type_name(field) == f"unsupported: {declared}"
