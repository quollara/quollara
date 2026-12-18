from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest

from quollara.core import arrow, ir
from quollara.core.delivery import (
    Deciding,
    Delivery,
    Finding,
    Looked,
    Schema,
    columns_of,
    partition_condition,
    partition_words,
    same_type,
    what_arrived,
)
from quollara.core.errors import SuiteDefinitionError
from quollara.core.result import (
    Column,
    DeliveryDefinition,
    DeliveryStep,
    FingerprintCovers,
    FingerprintKind,
    SchemaMismatch,
    SourceFile,
    SourceInfo,
    Status,
)
from quollara.delivery import File, Table, TablePartition

LOOKED_AT = datetime(2026, 11, 12, 6, 0, 4, tzinfo=UTC)
EXPECTED = Schema([("pickup_zone", pa.string()), ("quantity", pa.int64())])
TAGS = arrow.unsupported("tags", "int4[]", "postgres column 'tags' is int4[]")
"""A column Quollara cannot read, held as text in its place."""


def observed(*fields: tuple[str, pa.DataType]) -> pa.Schema:
    return pa.schema(list(fields))


class FakeTable:
    """A dataset that says it is a table, and nothing else."""

    name = "trades"
    delivery_kind = "table"


class FakeFile:
    name = "prices.csv"
    delivery_kind = "file"

    def __init__(self, looked: Looked) -> None:
        self._looked = looked

    def look(self) -> Looked:
        return self._looked


class TestSchema:
    def test_keeps_columns_in_order_with_strict_defaults(self) -> None:
        assert EXPECTED.columns == (
            ("pickup_zone", pa.string()),
            ("quantity", pa.int64()),
        )
        assert (EXPECTED.order, EXPECTED.extra) == ("exact", "fail")

    def test_takes_an_arrow_schema(self) -> None:
        schema = Schema(pa.schema([("a", pa.int32())]), order="any", extra="allow")

        assert schema.columns == (("a", pa.int32()),)
        assert (schema.order, schema.extra) == ("any", "allow")

    @pytest.mark.parametrize(
        ("columns", "error", "message"),
        [
            ([], ValueError, "at least one column"),
            ([("a", pa.int64()), ("a", pa.string())], ValueError, "repeat 'a'"),
            ([("", pa.int64())], ValueError, "must not be empty"),
            ([("a", "int64")], TypeError, "not a pyarrow type"),
            ([("a",)], TypeError, r"columns\[0\] is not a \(name, type\) pair"),
            ({"a": pa.int64()}, TypeError, "list of"),
        ],
    )
    def test_refuses_columns_that_are_not_name_type_pairs(
        self, columns: object, error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            Schema(columns)  # type: ignore[arg-type]

    @pytest.mark.parametrize(("order", "extra"), [("strict", "fail"), ("any", "no")])
    def test_refuses_unknown_order_or_extra(self, order: str, extra: str) -> None:
        with pytest.raises(ValueError, match=r"is '(exact' or 'any|fail' or 'allow)'"):
            Schema([("a", pa.int64())], order=order, extra=extra)  # type: ignore[arg-type]

    def test_finds_no_mismatch_in_the_expected_columns(self) -> None:
        assert (
            EXPECTED.mismatches(
                observed(("pickup_zone", pa.large_string()), ("quantity", pa.int64()))
            )
            == ()
        )

    def test_names_every_mismatch_at_once_with_its_facts(self) -> None:
        schema = Schema(
            [
                ("a", pa.string()),
                ("b", pa.int64()),
                ("c", pa.date32()),
                ("d", pa.bool_()),
            ]
        )
        seen = observed(
            ("c", pa.date32()), ("a", pa.string()), ("b", pa.string()), ("e", pa.int8())
        )

        assert schema.mismatches(seen) == (
            SchemaMismatch("column_missing", "missing column d", "d", expected="bool"),
            SchemaMismatch("column_extra", "extra column e", "e", observed="int8"),
            SchemaMismatch(
                "column_type_mismatch",
                "b is string, not int64",
                "b",
                expected="int64",
                observed="string",
            ),
            SchemaMismatch(
                "columns_out_of_order",
                "columns in the order c, a, b, not a, b, c",
                expected="a, b, c",
                observed="c, a, b",
            ),
        )

    def test_allows_other_columns_and_any_order_when_relaxed(self) -> None:
        schema = Schema(
            [("a", pa.string()), ("b", pa.int64())], order="any", extra="allow"
        )

        assert (
            schema.mismatches(
                observed(("x", pa.int8()), ("b", pa.int64()), ("a", pa.string()))
            )
            == ()
        )

    def test_with_extra_allowed_still_checks_the_order_of_its_own_columns(self) -> None:
        schema = Schema([("a", pa.string()), ("b", pa.int64())], extra="allow")

        [mismatch] = schema.mismatches(
            observed(("b", pa.int64()), ("x", pa.int8()), ("a", pa.string()))
        )

        assert mismatch.kind == "columns_out_of_order"
        assert mismatch.message == "columns in the order b, a, not a, b"

    def test_counts_values_that_do_not_read_as_their_type(self) -> None:
        seen = observed(("pickup_zone", pa.string()), ("quantity", pa.int64()))

        assert EXPECTED.mismatches(
            seen, invalid={"quantity": (3, 2000, "a valid int64")}
        ) == (
            SchemaMismatch(
                "column_values_invalid",
                "quantity: 3 of 2000 values are not a valid int64",
                "quantity",
                expected="int64",
                invalid=3,
                values=2000,
            ),
        )
        [one] = EXPECTED.mismatches(
            seen, invalid={"quantity": (1, 2000, "a valid int64")}
        )
        assert one.message == "quantity: 1 of 2000 values is not a valid int64"
        assert EXPECTED.mismatches(seen, invalid={"quantity": (0, 2000, "x")}) == ()

    def test_names_must_match_exactly(self) -> None:
        mismatches = EXPECTED.mismatches(
            observed(("Pickup_Zone", pa.string()), ("quantity", pa.int64()))
        )

        assert [(m.kind, m.column_name) for m in mismatches] == [
            ("column_missing", "pickup_zone"),
            ("column_extra", "Pickup_Zone"),
        ]

    def test_json_is_its_own_type(self) -> None:
        schema = Schema([("payload", pa.json_())])

        assert schema.mismatches(observed(("payload", pa.json_()))) == ()
        assert schema.mismatches(observed(("payload", pa.string()))) == (
            SchemaMismatch(
                "column_type_mismatch",
                "payload is string, not json",
                "payload",
                expected="json",
                observed="string",
            ),
        )

    @pytest.mark.parametrize("expected", [pa.string(), pa.json_(), pa.int64()])
    def test_a_column_it_cannot_read_matches_no_type(
        self, expected: pa.DataType
    ) -> None:
        # Its placeholder is text, so text was what passed before.
        schema = Schema([("tags", expected)])

        assert schema.mismatches(pa.schema([TAGS])) == (
            SchemaMismatch(
                "column_type_mismatch",
                f"tags is int4[], which Quollara cannot read exactly, not "
                f"{arrow.type_name(expected)}",
                "tags",
                expected=arrow.type_name(expected),
                observed="unsupported: int4[]",
            ),
        )

    def test_an_extra_column_it_cannot_read_is_named_by_its_engines_type(
        self,
    ) -> None:
        fields: list[pa.Field[Any]] = [
            pa.field("pickup_zone", pa.string()),
            pa.field("quantity", pa.int64()),
            TAGS,
        ]
        [extra] = EXPECTED.mismatches(pa.schema(fields))

        assert extra.observed == "unsupported: int4[]"

    def test_says_what_it_expects(self) -> None:
        assert EXPECTED.statement() == (
            "has the columns pickup_zone (string), quantity (int64), in this order, "
            "and no others"
        )
        relaxed = Schema([("a", pa.int64())], order="any", extra="allow")
        assert relaxed.statement() == (
            "has the columns a (int64), in any order, and maybe others"
        )

    def test_names_five_columns_then_says_how_many_more(self) -> None:
        wide = Schema([(f"c{i}", pa.int8()) for i in range(30)])

        assert wide.statement() == (
            "has the columns c0 (int8), c1 (int8), c2 (int8), c3 (int8), c4 (int8) "
            "and 25 more, in this order, and no others"
        )

    def test_records_its_columns_numbered_from_1(self) -> None:
        assert EXPECTED.recorded == (
            Column("pickup_zone", 1, "string"),
            Column("quantity", 2, "int64"),
        )


class TestColumnsOf:
    def test_numbers_an_arrow_schema_from_1_with_arrow_type_names(self) -> None:
        schema = pa.schema([("at", pa.timestamp("us", tz="UTC")), ("n", pa.int8())])

        assert columns_of(schema) == (
            Column("at", 1, "timestamp[us, tz=UTC]"),
            Column("n", 2, "int8"),
        )

    def test_names_json_and_columns_it_cannot_read_plainly(self) -> None:
        schema = pa.schema([pa.field("payload", pa.json_()), TAGS])

        assert columns_of(schema) == (
            Column("payload", 1, "json"),
            Column("tags", 2, "unsupported: int4[]"),
        )
        assert columns_of([("payload", pa.json_())]) == (Column("payload", 1, "json"),)


class TestSameType:
    @pytest.mark.parametrize(
        ("observed", "expected"),
        [
            (pa.large_string(), pa.string()),
            (pa.string_view(), pa.string()),
            (pa.dictionary(pa.int32(), pa.string()), pa.string()),
            (pa.large_binary(), pa.binary()),
            (pa.large_list(pa.large_string()), pa.list_(pa.string())),
            (pa.timestamp("ns", tz="UTC"), pa.timestamp("us", tz="UTC")),
            (pa.timestamp("ms"), pa.timestamp("s")),
            (pa.json_(pa.large_string()), pa.json_()),
            (
                pa.struct([("a", pa.large_string())]),
                pa.struct([("a", pa.string())]),
            ),
        ],
    )
    def test_ignores_how_values_are_stored(
        self, observed: pa.DataType, expected: pa.DataType
    ) -> None:
        assert same_type(observed, expected)

    @pytest.mark.parametrize(
        ("observed", "expected"),
        [
            (pa.int32(), pa.int64()),
            (pa.uint64(), pa.int64()),
            (pa.float32(), pa.float64()),
            (pa.decimal128(10, 2), pa.decimal128(10, 3)),
            (pa.timestamp("us", tz="UTC"), pa.timestamp("us")),
            (pa.timestamp("us", tz="UTC"), pa.timestamp("us", tz="Europe/London")),
            (pa.string(), pa.binary()),
            (pa.date32(), pa.timestamp("us")),
            (pa.json_(), pa.string()),
            (pa.string(), pa.json_()),
        ],
    )
    def test_counts_width_precision_and_time_zone(
        self, observed: pa.DataType, expected: pa.DataType
    ) -> None:
        assert not same_type(observed, expected)


class TestDelivery:
    def test_needs_an_availability(self) -> None:
        with pytest.raises(TypeError, match="Delivery needs availability="):
            Delivery()

    def test_refuses_what_is_not_an_adapter(self) -> None:
        with pytest.raises(TypeError, match=r"adapter from qa\.delivery, got str"):
            Delivery(availability="file")  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("min_rows", "error"), [(-1, ValueError), (True, TypeError), (1.0, TypeError)]
    )
    def test_refuses_min_rows_that_is_not_a_count(
        self, min_rows: object, error: type[Exception]
    ) -> None:
        with pytest.raises(error, match="min_rows"):
            Delivery(availability=File(), min_rows=min_rows)  # type: ignore[arg-type]

    def test_refuses_a_schema_that_is_not_a_schema(self) -> None:
        with pytest.raises(TypeError, match=r"expected_schema must be a qa\.Schema"):
            Delivery(availability=File(), expected_schema={"a": pa.int64()})  # type: ignore[arg-type]

    def test_version_leaves_out_the_values_of_the_run(self) -> None:
        monday = Delivery(availability=TablePartition(day=date(2026, 11, 9)))
        tuesday = Delivery(availability=TablePartition(day=date(2026, 11, 10)))

        assert monday.version == tuesday.version
        assert len(monday.version) == 64

    @pytest.mark.parametrize(
        "other",
        [
            Delivery(availability=Table()),
            Delivery(availability=TablePartition(day=1), min_rows=0),
            Delivery(availability=TablePartition(day=1), expected_schema=EXPECTED),
        ],
    )
    def test_version_changes_with_the_declaration(self, other: Delivery) -> None:
        assert Delivery(availability=TablePartition(day=1)).version != other.version

    def test_says_what_each_step_expects(self) -> None:
        delivery = Delivery(
            availability=TablePartition(day=date(2026, 11, 12)),
            expected_schema=EXPECTED,
            min_rows=2,
        )

        assert delivery.statements("trades") == {
            "availability": "trades has rows where day is 2026-11-12",
            "readable": "trades can be read",
            "expected_schema": (
                "trades has the columns pickup_zone (string), quantity (int64), "
                "in this order, and no others"
            ),
            "rows": "trades has at least 2 rows",
        }
        assert "expected_schema" not in Delivery(availability=Table()).statements("t")

    def test_its_definition_is_the_declaration_as_records_hold_it(self) -> None:
        delivery = Delivery(
            availability=TablePartition(day=date(2026, 11, 12)),
            expected_schema=Schema([("a", pa.int64())], order="any"),
            min_rows=0,
        )

        assert delivery.definition == DeliveryDefinition(
            "table_partition", "1", 0, (Column("a", 1, "int64"),), "any", "fail"
        )
        assert delivery.version == delivery.definition.version
        without = Delivery(availability=Table()).definition
        assert (without.expected_columns, without.order, without.extra) == (
            (),
            None,
            None,
        )


class TestAvailability:
    def test_applies_to_its_kind_of_source(self) -> None:
        Table().check(FakeTable())

    def test_refusal_names_the_adapters_that_apply(self) -> None:
        with pytest.raises(SuiteDefinitionError) as refused:
            File().check(FakeTable())

        assert str(refused.value) == (
            "delivery: qa.delivery.File applies to a file, and 'trades' is a table; "
            "use qa.delivery.Table() or qa.delivery.TablePartition()"
        )

    def test_refuses_a_source_that_says_nothing_about_its_delivery(self) -> None:
        class Opaque:
            name = "resource"

        with pytest.raises(SuiteDefinitionError, match="Opaque gives no delivery"):
            Table().check(Opaque())

    def test_looks_where_the_source_can(self) -> None:
        looked = Looked("/x", missing="no file /x", reason="file_missing")

        assert File().look(FakeFile(looked)) == looked
        assert Table().look(FakeTable()) is None


class TestLooked:
    def test_is_there_when_something_was_found(self) -> None:
        assert Looked("/x", (SourceFile("/x"),)).there
        assert not Looked("/x", missing="no file /x", reason="file_missing").there

    @pytest.mark.parametrize(
        ("found", "missing"), [((), None), ((SourceFile("/x"),), "no file /x")]
    )
    def test_says_why_exactly_when_nothing_is_there(
        self, found: tuple[SourceFile, ...], missing: str | None
    ) -> None:
        with pytest.raises(ValueError, match="missing says why"):
            Looked("/x", found, missing)

    def test_gives_a_reason_exactly_with_missing(self) -> None:
        with pytest.raises(ValueError, match="reason is given with missing"):
            Looked("/x", missing="no file /x")
        with pytest.raises(ValueError, match="reason is given with missing"):
            Looked("/x", (SourceFile("/x"),), reason="file_missing")

    def test_its_finding_is_why_nothing_is_there(self) -> None:
        looked = Looked("/x", missing="no file /x", reason="file_missing")

        assert looked.finding == Finding("file_missing", "no file /x")
        assert Looked("/x", (SourceFile("/x"),)).finding is None


class TestPartitionCondition:
    def test_joins_one_equality_per_column_in_name_order(self) -> None:
        condition = partition_condition({"region": "east", "day": date(2026, 11, 12)})

        assert condition == ir.col("day").eq(date(2026, 11, 12)) & ir.col("region").eq(
            "east"
        )
        assert ir.slice_of(condition) == {"day": date(2026, 11, 12), "region": "east"}

    @pytest.mark.parametrize("value", [None, [1], object()])
    def test_refuses_values_a_column_cannot_hold(self, value: object) -> None:
        with pytest.raises(TypeError, match="day"):
            partition_condition({"day": value})  # type: ignore[dict-item]

    def test_refuses_no_values(self) -> None:
        with pytest.raises(TypeError, match="at least one"):
            partition_condition({})

    def test_says_the_values_in_words(self) -> None:
        assert partition_words({"day": date(2026, 11, 12), "n": Decimal("1.5")}) == (
            "day is 2026-11-12 and n is 1.5"
        )


WRITTEN = datetime(2026, 11, 12, 5, 30, tzinfo=UTC)
DIGEST = "ab" * 32


def read(*, fingerprint: str | None = DIGEST) -> SourceInfo:
    return SourceInfo(
        name="trips.parquet",
        taken_at=LOOKED_AT,
        modified_at=WRITTEN,
        fingerprint_kind=None if fingerprint is None else FingerprintKind.SHA256,
        fingerprint=fingerprint,
        fingerprint_covers=None if fingerprint is None else FingerprintCovers.FILE,
    )


class TestWhatArrived:
    def test_a_whole_source_gives_its_write_time_and_version(self) -> None:
        assert what_arrived(File(), read()) == (WRITTEN, f"sha256:{DIGEST}")
        assert what_arrived(Table(), read(fingerprint=None)) == (WRITTEN, None)

    def test_part_of_a_table_has_neither(self) -> None:
        assert what_arrived(TablePartition(month=date(2026, 11, 1)), read()) == (
            None,
            None,
        )

    def test_nothing_read_says_nothing(self) -> None:
        assert what_arrived(File(), None) == (None, None)


class TestDeciding:
    def test_with_nothing_decided_every_step_is_stopped_by_the_run(self) -> None:
        result = Deciding(Delivery(availability=File()), "a.csv", LOOKED_AT).result(
            None
        )

        assert result.status is Status.NOT_RUN
        assert [(s.stopped_by, s.message) for s in result.steps.values()] == [
            ("run", None)
        ] * 3

    def test_after_not_there_the_rest_are_stopped_by_it_and_say_why(self) -> None:
        deciding = Deciding(
            Delivery(availability=File(), expected_schema=EXPECTED), "a.csv", LOOKED_AT
        )
        deciding.not_there(Finding("file_missing", "no file /a.csv"))

        result = deciding.result(None)

        assert deciding.failed
        assert result.availability == DeliveryStep(
            Status.FAILED,
            "a.csv is there",
            "no file /a.csv",
            reason="file_missing",
        )
        later = list(result.steps.values())[1:]
        assert [(s.status, s.stopped_by, s.message) for s in later] == [
            (Status.NOT_RUN, "availability", "the delivery is not there")
        ] * 3
        assert result.failed_step == "availability"
        assert result.problem == "the delivery is not there"

    def test_each_step_says_what_it_expects(self) -> None:
        deciding = Deciding(
            Delivery(availability=File(), expected_schema=EXPECTED), "a.csv", LOOKED_AT
        )

        statements = [s.statement for s in deciding.result(None).steps.values()]

        assert statements == [
            "a.csv is there",
            "a.csv can be read",
            "a.csv has the columns pickup_zone (string), quantity (int64), in this "
            "order, and no others",
            "a.csv has at least 1 row",
        ]

    def test_unreadable_passes_availability_and_fails_readable(self) -> None:
        deciding = Deciding(Delivery(availability=File()), "a.csv", LOOKED_AT)
        deciding.unreadable(
            Finding("data_invalid", "could not read the CSV", {"rows": 1})
        )

        result = deciding.result(None)

        assert result.availability.status is Status.PASSED
        assert result.readable.status is Status.FAILED
        assert result.readable.reason == "data_invalid"
        assert dict(result.readable.details) == {"rows": 1}
        assert result.rows.message == "the delivery cannot be read"
        assert result.rows.stopped_by == "readable"

    def test_schema_mismatches_fail_before_the_rows_are_judged(self) -> None:
        deciding = Deciding(
            Delivery(availability=File(), expected_schema=EXPECTED), "a.csv", LOOKED_AT
        )
        deciding.read(observed(("pickup_zone", pa.string())), 5, {})

        result = deciding.result(None)

        assert result.expected_schema is not None
        assert [m.message for m in result.schema_mismatches] == [
            "missing column quantity"
        ]
        assert result.expected_schema.reason == "columns_mismatch"
        assert result.expected_schema.message == "missing column quantity"
        assert result.rows.status is Status.NOT_RUN
        assert result.rows.stopped_by == "expected_schema"
        # Counted, though not judged.
        assert result.observed_rows == 5

    def test_found_there_and_then_stopped_leaves_the_rest_undecided(self) -> None:
        deciding = Deciding(Delivery(availability=File()), "a.csv", LOOKED_AT)
        deciding.there()

        result = deciding.result(None)

        assert result.availability.status is Status.PASSED
        assert result.availability.message is None
        later = list(result.steps.values())[1:]
        assert [(s.status, s.stopped_by) for s in later] == [
            (Status.NOT_RUN, "run")
        ] * 2
        assert result.readable.message is None
        assert result.status is Status.NOT_RUN
        assert result.observed_rows is None

    @pytest.mark.parametrize(
        ("rows", "min_rows", "status"),
        [(0, 1, Status.FAILED), (1, 1, Status.PASSED), (0, 0, Status.PASSED)],
    )
    def test_rows_pass_from_min_rows(
        self, rows: int, min_rows: int, status: Status
    ) -> None:
        deciding = Deciding(
            Delivery(availability=File(), min_rows=min_rows), "a.csv", LOOKED_AT
        )
        deciding.read(observed(("a", pa.int64())), rows, {})

        result = deciding.result(None)

        assert result.rows.status is status
        assert result.observed_rows == rows
        assert result.status is status
        if status is Status.FAILED:
            assert result.rows.reason == "rows_too_few"
            assert dict(result.rows.details) == {"rows": rows, "min_rows": min_rows}

    def test_an_adapter_that_decides_from_rows_fails_availability(self) -> None:
        deciding = Deciding(
            Delivery(availability=TablePartition(day=date(2026, 11, 13))),
            "trades",
            LOOKED_AT,
        )
        deciding.read(observed(("day", pa.date32())), 0, {})

        result = deciding.result(None)

        assert result.availability.message == "no rows where day is 2026-11-13"
        assert result.availability.reason == "rows_missing"
        assert result.readable.status is Status.NOT_RUN
        assert result.parameters == {"day": date(2026, 11, 13)}
        assert result.key == "day=2026-11-13"
        assert (
            result.availability.statement == "trades has rows where day is 2026-11-13"
        )
