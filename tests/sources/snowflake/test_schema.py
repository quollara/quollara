import pyarrow as pa
import pytest

from quollara.sources.snowflake._schema import declared_schema


def column(
    kind: str,
    precision: int | None = None,
    scale: int | None = None,
    fraction: int | None = None,
) -> dict[str, object]:
    return {
        "name": "c",
        "type": kind,
        "precision": precision,
        "scale": scale,
        "datetime_precision": fraction,
        "nullable": "YES",
    }


class TestDeclaredSchema:
    @pytest.mark.parametrize(
        ("given", "expected"),
        [
            (column("NUMBER", 18, 0), pa.int64()),
            (column("NUMBER", 12, 2), pa.decimal128(12, 2)),
            (column("FLOAT"), pa.float64()),
            (column("TEXT"), pa.string()),
            (column("BOOLEAN"), pa.bool_()),
            (column("BINARY"), pa.binary()),
            (column("DATE"), pa.date32()),
            (column("TIMESTAMP_NTZ", fraction=6), pa.timestamp("us")),
            (column("TIMESTAMP_TZ", fraction=3), pa.timestamp("us", "UTC")),
            (column("TIMESTAMP_LTZ", fraction=6), pa.timestamp("us", "UTC")),
            (column("TIME", fraction=6), pa.time64("us")),
            (column("VARIANT"), pa.json_()),
            (column("OBJECT"), pa.json_()),
            (column("ARRAY"), pa.json_()),
        ],
    )
    def test_maps_each_type_exactly(
        self, given: dict[str, object], expected: pa.DataType
    ) -> None:
        schema, guards = declared_schema([given])

        assert schema.field("c").type == expected
        assert guards == {}

    def test_guards_values_its_arrow_type_cannot_hold(self) -> None:
        schema, guards = declared_schema(
            [
                column("NUMBER", 38, 0),
                {**column("TIMESTAMP_NTZ", fraction=9), "name": "t"},
            ]
        )

        assert schema.field("c").type == pa.int64()
        assert guards["c"].valid == "a whole number that fits signed Int64"
        assert "BETWEEN -9223372036854775808" in guards["c"].condition
        assert guards["t"].valid == "a time to the microsecond"

    @pytest.mark.parametrize("kind", ["GEOGRAPHY", "VECTOR", "FILE"])
    def test_marks_a_type_it_cannot_read_with_the_reason(self, kind: str) -> None:
        schema, _ = declared_schema([column(kind)])

        metadata = schema.field("c").metadata
        assert metadata is not None
        assert metadata[b"quollara:unsupported"].decode() == (
            f"snowflake column 'c' has type {kind}, which Quollara cannot read exactly"
        )
