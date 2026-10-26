import pyarrow as pa
import pytest

from quollara.sources.sqlserver._schema import declared_schema


class TestDeclaredSchema:
    @pytest.mark.parametrize(
        ("kind", "precision", "scale", "expected"),
        [
            ("bit", 1, 0, pa.bool_()),
            ("tinyint", 3, 0, pa.int16()),
            ("smallint", 5, 0, pa.int16()),
            ("int", 10, 0, pa.int32()),
            ("bigint", 19, 0, pa.int64()),
            ("real", 24, 0, pa.float32()),
            ("float", 24, 0, pa.float32()),
            ("float", 53, 0, pa.float64()),
            ("decimal", 38, 12, pa.decimal128(38, 12)),
            ("numeric", 10, 2, pa.decimal128(10, 2)),
            ("money", 19, 4, pa.decimal128(19, 4)),
            ("smallmoney", 10, 4, pa.decimal128(10, 4)),
            ("nvarchar", 0, 0, pa.string()),
            ("varchar", 0, 0, pa.string()),
            ("nchar", 0, 0, pa.string()),
            ("char", 0, 0, pa.string()),
            ("date", 0, 0, pa.date32()),
            ("datetime2", 0, 6, pa.timestamp("us")),
            ("smalldatetime", 0, 0, pa.timestamp("us")),
            ("time", 0, 6, pa.time64("us")),
            ("varbinary", 0, 0, pa.binary()),
            ("binary", 0, 0, pa.binary()),
            ("timestamp", 0, 0, pa.binary()),
        ],
    )
    def test_declared_types_and_nullability_are_preserved(
        self, kind: str, precision: int, scale: int, expected: pa.DataType
    ) -> None:
        schema = declared_schema(
            [
                dict(
                    name="value",
                    type=kind,
                    precision=precision,
                    scale=scale,
                    nullable=False,
                )
            ]
        )
        assert schema == pa.schema([pa.field("value", expected, nullable=False)])

    @pytest.mark.parametrize(
        ("kind", "scale"),
        [
            ("datetime2", 7),
            ("time", 7),
            ("datetimeoffset", 6),
            ("datetime", 3),
            ("xml", 0),
            ("geography", 0),
            ("uniqueidentifier", 0),
            ("sql_variant", 0),
        ],
    )
    def test_unsupported_fields_keep_an_explicit_reason(
        self, kind: str, scale: int
    ) -> None:
        field = declared_schema(
            [dict(name="value", type=kind, precision=0, scale=scale, nullable=True)]
        ).field("value")
        assert field.metadata is not None
        assert kind.encode() in field.metadata[b"quollara:unsupported"]
