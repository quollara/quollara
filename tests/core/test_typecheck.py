import datetime
import decimal
from decimal import Decimal

import pyarrow as pa
import pytest
from support.errors import messages, typed
from support.nodes import CONCRETE_NODES, UnknownExpr

from quollara.core import ir, typecheck
from quollara.core.errors import (
    ErrorType,
    IRTypeError,
    QuollaraError,
    error_type_of,
)
from quollara.core.runtime import ComputeResult, Plan
from quollara.core.typecheck import TypeFamily

FIELDS: list[tuple[str, pa.DataType]] = [
    ("Licence No.", pa.string()),
    ("Ward", pa.int64()),
    ("Active", pa.bool_()),
    ("Cancel Date", pa.date32()),
    ("Untyped", pa.null()),
    ("Score", pa.float64()),
    ("Fee", pa.decimal128(7, 2)),
    ("Issued", pa.timestamp("us", tz="America/Toronto")),
    ("Created", pa.timestamp("us")),
    ("Tags", pa.list_(pa.string())),
]


SCHEMA = pa.schema(FIELDS)
AMBIGUOUS_FIELDS: list[tuple[str, pa.DataType]] = [
    ("x", pa.int64()),
    ("x", pa.string()),
]


ward, active, untyped = ir.col("Ward"), ir.col("Active"), ir.col("Untyped")


UTC_NOON = datetime.datetime(2026, 1, 1, 12, tzinfo=datetime.UTC)


NAIVE_NOON = datetime.datetime(2026, 1, 1, 12)


ORDER_FIELDS: list[tuple[str, pa.DataType]] = [
    ("quantity", pa.int64()),
    ("status", pa.string()),
]


ORDERS = pa.schema(ORDER_FIELDS)


QUANTITY, STATUS = ir.col("quantity"), ir.col("status")


PAID = STATUS.eq("paid")


class TestBindings:
    def test_the_nearest_element_is_depth_zero(self) -> None:
        outer = pa.field("element", pa.string())
        inner = pa.field("element", pa.int64())

        bindings = typecheck.Bindings(pa.schema([])).inside(outer).inside(inner)

        assert typecheck.access_field(ir.Element(0), bindings) == inner
        assert typecheck.access_field(ir.Element(1), bindings) == outer
        with pytest.raises(IRTypeError, match="outside its list predicate"):
            typecheck.access_field(ir.Element(2), bindings)

    def test_an_element_reads_its_type_only_through_its_bindings(self) -> None:
        element = pa.field("element", pa.int64())
        schema = pa.schema([("n", pa.int64())])
        node = ir.Element(0).gt(ir.col("n"))

        inside = typecheck.Bindings(schema).inside(element)

        assert typecheck.check(node, inside) is typecheck.TypeFamily.BOOLEAN
        with pytest.raises(IRTypeError, match="outside its list predicate"):
            typecheck.check(node, schema)

    def test_a_schema_binds_the_dataset_columns_alone(self) -> None:
        schema = pa.schema([("n", pa.int64())])
        node = ir.col("n") + 1

        bindings = typecheck.Bindings(schema)

        assert typecheck.addition_type(node, schema) == pa.int64()
        assert typecheck.addition_type(node, bindings) == pa.int64()


class TestAccessField:
    def test_mixed_paths_keep_leaf_constraints_and_parent_nullability(self) -> None:
        schema = pa.schema(
            [
                pa.field(
                    "root",
                    pa.struct(
                        [
                            pa.field(
                                "items",
                                pa.list_(
                                    pa.struct(
                                        [
                                            pa.field(
                                                "amount",
                                                pa.decimal128(10, 2),
                                                nullable=False,
                                            )
                                        ]
                                    )
                                ),
                                nullable=False,
                            )
                        ]
                    ),
                    nullable=True,
                )
            ]
        )
        selected = ir.col("root").field("items").list_get(0).field("amount")
        field = typecheck.access_field(selected, schema)
        assert field.type == pa.decimal128(10, 2)
        assert field.nullable is True
        assert typecheck.addition_type(selected + selected, schema) == pa.decimal128(
            11, 2
        )

    @pytest.mark.parametrize(
        ("node", "schema", "message", "error_type"),
        [
            (ir.col("missing"), pa.schema([]), "not found", ErrorType.NOT_FOUND),
            (
                ir.col("x"),
                pa.schema(AMBIGUOUS_FIELDS),
                "ambiguous",
                ErrorType.INVALID_DATA,
            ),
            (
                ir.col("x").field("a"),
                pa.schema([("x", pa.int64())]),
                "expects a struct",
                ErrorType.INVALID_DEFINITION,
            ),
            (
                ir.col("x").field("a"),
                pa.schema([("x", pa.struct([("b", pa.int64())]))]),
                "not found",
                ErrorType.NOT_FOUND,
            ),
            (
                ir.col("x").field("a"),
                pa.schema([("x", pa.struct([("a", pa.int64()), ("a", pa.string())]))]),
                "ambiguous",
                ErrorType.INVALID_DATA,
            ),
            (
                ir.col("x").list_get(0),
                pa.schema([("x", pa.int64())]),
                "expects a list",
                ErrorType.INVALID_DEFINITION,
            ),
            (
                ir.col("x").list_len(),
                pa.schema([("x", pa.int64())]),
                "expects a list",
                ErrorType.INVALID_DEFINITION,
            ),
            (
                ir.lit(1).field("a"),
                pa.schema([]),
                "not a column",
                ErrorType.INVALID_DEFINITION,
            ),
        ],
    )
    def test_invalid_paths_are_type_errors(
        self,
        node: ir.Expr,
        schema: pa.Schema,
        message: str,
        error_type: ErrorType,
    ) -> None:
        with pytest.raises(IRTypeError, match=message) as excinfo:
            typecheck.check(node, schema)

        assert excinfo.value.error_type is error_type

    def test_leaf_metadata_does_not_inherit_unsupported_siblings(self) -> None:
        field = pa.field(
            "x",
            pa.struct(
                [
                    pa.field("ok", pa.int64()),
                    pa.field(
                        "bad", pa.string(), metadata={b"quollara:unsupported": b"JSON"}
                    ),
                ]
            ),
            metadata={b"quollara:unsupported": b"JSON"},
        )
        selected = typecheck.access_field(ir.col("x").field("ok"), pa.schema([field]))
        assert selected.metadata is None
        assert selected.type == pa.int64()


class TestFamilyOf:
    @pytest.mark.parametrize(
        ("arrow_type", "family"),
        [
            (pa.bool_(), TypeFamily.BOOLEAN),
            (pa.int8(), TypeFamily.INTEGER),
            (pa.uint64(), TypeFamily.INTEGER),
            (pa.float32(), TypeFamily.FLOATING),
            (pa.decimal128(5, 2), TypeFamily.DECIMAL),
            (pa.string(), TypeFamily.STRING),
            (pa.large_string(), TypeFamily.STRING),
            (pa.string_view(), TypeFamily.STRING),
            (pa.dictionary(pa.int32(), pa.string()), TypeFamily.STRING),
            (pa.run_end_encoded(pa.int32(), pa.int64()), TypeFamily.INTEGER),
            (pa.binary(), TypeFamily.BINARY),
            (pa.binary_view(), TypeFamily.BINARY),
            (pa.date32(), TypeFamily.DATE),
            (pa.timestamp("us", tz="America/Toronto"), TypeFamily.TIMESTAMP),
            (pa.time64("us"), TypeFamily.TIME),
            (pa.duration("s"), TypeFamily.DURATION),
            (pa.list_(pa.int64()), TypeFamily.NESTED),
            (pa.struct([("a", pa.int64())]), TypeFamily.NESTED),
            (pa.null(), TypeFamily.NULL),
            (pa.month_day_nano_interval(), TypeFamily.OTHER),
        ],
        ids=str,
    )
    def test_maps_each_arrow_type_to_its_family(
        self, arrow_type: pa.DataType, family: TypeFamily
    ) -> None:
        assert typecheck.family_of(arrow_type) is family


class TestLiteralFamily:
    @pytest.mark.parametrize(
        ("value", "family"),
        [
            (True, TypeFamily.BOOLEAN),
            (1, TypeFamily.INTEGER),
            (1.5, TypeFamily.FLOATING),
            (decimal.Decimal("1.50"), TypeFamily.DECIMAL),
            ("A", TypeFamily.STRING),
            (datetime.date(2026, 1, 1), TypeFamily.DATE),
            (NAIVE_NOON, TypeFamily.TIMESTAMP),
            (datetime.time(12), TypeFamily.TIME),
            (datetime.timedelta(days=1), TypeFamily.DURATION),
        ],
        ids=repr,
    )
    def test_maps_each_literal_to_its_family(
        self, value: object, family: TypeFamily
    ) -> None:
        assert typecheck.literal_family(value) is family  # type: ignore[arg-type]


class TestCheck:
    @pytest.mark.parametrize(
        "dtype", [pa.int64(), pa.decimal128(7, 2), pa.string(), pa.bool_()]
    )
    @pytest.mark.parametrize("literal_first", [False, True])
    def test_near_with_within_rejects_nonfloating_operands(
        self, dtype: pa.DataType, literal_first: bool
    ) -> None:
        column = ir.col("x")
        node = (
            ir.lit(1.0).near(column, within=0.1)
            if literal_first
            else column.near(1.0, within=0.1)
        )

        with pytest.raises(IRTypeError, match="within= is a tolerance for floating"):
            typecheck.check(node, pa.schema([("x", dtype)]))

    @pytest.mark.parametrize("dtype", [pa.string(), pa.bool_()])
    def test_near_without_within_rejects_what_is_not_a_number(
        self, dtype: pa.DataType
    ) -> None:
        with pytest.raises(IRTypeError, match="near expects a number"):
            typecheck.check(ir.col("x").near(1.0), pa.schema([("x", dtype)]))

    @pytest.mark.parametrize("dtype", [pa.float32(), pa.float64(), pa.null()])
    def test_near_accepts_floats_and_missing_values(self, dtype: pa.DataType) -> None:
        schema = pa.schema([("x", dtype)])

        assert typecheck.check(ir.col("x").near(1.0, within=0), schema) is (
            TypeFamily.BOOLEAN
        )

    @pytest.mark.parametrize("value", [1, Decimal("1.5")])
    @pytest.mark.parametrize("literal_first", [False, True])
    def test_near_reads_numeric_literals_as_floats(
        self, value: int | Decimal, literal_first: bool
    ) -> None:
        schema = pa.schema([("x", pa.float32())])
        node = (
            ir.lit(value).near(ir.col("x"), within=0.1)
            if literal_first
            else ir.col("x").near(value, within=0.1)
        )

        assert typecheck.check(node, schema) is TypeFamily.BOOLEAN

    def test_near_rejects_an_inexact_numeric_literal(self) -> None:
        node = ir.col("x").near(2**53 + 1, within=0.1)

        with pytest.raises(IRTypeError, match="a double cannot hold it exactly"):
            typecheck.check(node, pa.schema([("x", pa.float64())]))

    @pytest.mark.parametrize(
        ("node", "message"),
        [
            (
                ir.col("i").ge(ir.col("f")),
                "ge cannot compare col('i') (int64) with col('f') (double): "
                "columns of different number types; declare one type for both, "
                "such as with schema=",
            ),
            (
                ir.col("i").eq(ir.col("f").add(1.0)),
                "eq cannot compare col('i') (int64) with col('f').add(1.0) "
                "(floating): values of different number types; declare one number "
                "type for their columns, such as with schema=",
            ),
            (
                ir.lit(1).eq(1.0),
                "eq cannot compare 1 (integer) with 1.0 (floating): "
                "values of different number types; write both as one type",
            ),
            (
                ir.lit(Decimal("1")).is_in([1]),
                "is_in cannot compare 1 (decimal) with 1 (integer): "
                "values of different number types; write both as one type",
            ),
            (
                ir.lit(1).between(0, 2.0),
                "between cannot compare 1 (integer) with 2.0 (floating): "
                "values of different number types; write both as one type",
            ),
        ],
        ids=str,
    )
    def test_two_numeric_operands_of_different_families_are_refused(
        self, node: ir.Expr, message: str
    ) -> None:
        fields: list[tuple[str, pa.DataType]] = [("i", pa.int64()), ("f", pa.float64())]
        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check(node, pa.schema(fields))

        assert str(excinfo.value) == message

    def test_between_checks_bound_order_in_the_declared_number_family(self) -> None:
        schema = pa.schema([("x", pa.decimal128(20, 18))])
        upper = Decimal("0.100000000000000001")
        node = ir.col("x").between(0.1, upper)

        assert typecheck.check(node, schema) is TypeFamily.BOOLEAN
        assert typecheck.resolve(node, schema) == ir.col("x").between(
            Decimal("0.1"), upper
        )

    def test_string_and_boolean_type_requirements(self) -> None:
        schema = pa.schema([("a", pa.int64())])
        with pytest.raises(IRTypeError, match="is_valid_date expects a string"):
            typecheck.check(ir.col("a").is_valid_date(), schema)
        with pytest.raises(IRTypeError, match="count_true expects a boolean"):
            typecheck.check(ir.count_true(ir.col("a")), schema)

    @pytest.mark.parametrize(
        ("node", "family"),
        [
            (ward, TypeFamily.INTEGER),
            (ir.col("Cancel Date"), TypeFamily.DATE),
            (ward.is_null(), TypeFamily.BOOLEAN),
            (ward.is_not_null() & ~active, TypeFamily.BOOLEAN),
            (ir.row_count(), TypeFamily.INTEGER),
            (ir.count(ir.col("Licence No.")), TypeFamily.INTEGER),
            (ir.count_where(active | ward.is_null()), TypeFamily.INTEGER),
        ],
        ids=str,
    )
    def test_well_typed_nodes_return_their_family(
        self, node: ir.Node, family: TypeFamily
    ) -> None:
        assert typecheck.check(node, SCHEMA) is family

    @pytest.mark.parametrize(
        "node",
        [
            ir.count_where(untyped),
            ir.count_where(~untyped),
            ir.count_where(untyped & active),
            ir.count_where(~(active.is_null() | untyped)),
        ],
        ids=str,
    )
    def test_untyped_columns_are_accepted_where_booleans_are_required(
        self,
        node: ir.Node,
    ) -> None:
        assert typecheck.check(node, SCHEMA) is TypeFamily.INTEGER

    @pytest.mark.parametrize(
        ("node", "message"),
        [
            (
                ir.count_where(ir.col("Cancel Date").is_null() & ward),
                "& expects a boolean, but col('Ward') is int64",
            ),
            (ir.count_where(~ward), "~ expects a boolean, but col('Ward') is int64"),
            (
                ir.count_where(ward),
                "count_where expects a boolean, but col('Ward') is int64",
            ),
            (
                ir.count_where(active | ir.col("Licence No.")),
                "| expects a boolean, but col('Licence No.') is string",
            ),
            (ir.count(ir.col("Phone")), "column 'Phone' not found"),
            (
                ir.count_where(ir.col("Phone").is_null() & ir.col("Fax").is_null()),
                "columns 'Phone', 'Fax' not found",
            ),
        ],
        ids=str,
    )
    def test_ill_typed_nodes_raise_with_the_users_expression(
        self, node: ir.Node, message: str
    ) -> None:
        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check(node, SCHEMA)

        assert str(excinfo.value) == message

    def test_duplicate_column_names_are_ambiguous(self) -> None:
        schema = pa.schema([("Licence No.", pa.string()), ("Licence No.", pa.string())])

        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check(ir.count(ir.col("Licence No.")), schema)

        assert str(excinfo.value) == (
            "column 'Licence No.' is ambiguous: the dataset has 2 columns with that "
            "name"
        )
        # The definition cannot choose between them; the data must.
        assert excinfo.value.error_type is ErrorType.INVALID_DATA

    def test_missing_columns_are_not_found_with_advice_for_several(self) -> None:
        node = ir.count_where(ir.col("Phone").is_null() & ir.col("Fax").is_null())

        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check(node, SCHEMA)

        assert excinfo.value.error_type is ErrorType.NOT_FOUND
        assert excinfo.value.helps == "Check the names against the data's columns."

    def test_other_type_errors_are_invalid_definitions(self) -> None:
        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check(ir.count_where(~ward), SCHEMA)

        assert excinfo.value.error_type is ErrorType.INVALID_DEFINITION

    def test_node_without_a_type_rule_raises(self) -> None:
        with pytest.raises(IRTypeError, match="IR node 'UnknownExpr' has no type rule"):
            typecheck.check(ir.count_where(UnknownExpr()), SCHEMA)

    @pytest.mark.parametrize("node_type", CONCRETE_NODES, ids=lambda n: n.__name__)
    def test_every_node_defined_in_the_ir_has_a_type_rule(
        self,
        node_type: type[ir.Node],
    ) -> None:
        assert typecheck.has_rule(node_type)

    @pytest.mark.parametrize(
        "node",
        [
            ward.ge(1),
            ward.ge(1.0),
            ward.eq(ir.col("Ward")),
            ir.col("Fee").lt(10),
            ir.col("Score").gt(decimal.Decimal("2.5")),
            ir.col("Licence No.").lt("B"),
            active.eq(False),
            ir.col("Cancel Date").ge(datetime.date(2026, 1, 1)),
            ir.col("Issued").gt(UTC_NOON),
            ir.col("Created").gt(NAIVE_NOON),
            untyped.eq("anything"),
            ward.is_in([1, 2.0, decimal.Decimal("3")]),
            ward.is_in([]),
            ir.col("Licence No.").between("A", "C"),
        ],
        ids=str,
    )
    def test_comparable_operands_are_accepted(self, node: ir.Expr) -> None:
        assert typecheck.check(node, SCHEMA) is TypeFamily.BOOLEAN

    @pytest.mark.parametrize(
        ("node", "message"),
        [
            (ward.ge("1"), "ge cannot compare col('Ward') (int64) with '1' (string)"),
            (
                ward.eq(True),
                "eq cannot compare col('Ward') (int64) with True (boolean)",
            ),
            (
                ward.eq(ir.col("Licence No.")),
                "eq cannot compare col('Ward') (int64) with col('Licence No.') "
                "(string)",
            ),
            (
                ir.col("Licence No.").is_in(["A", 5]),
                "is_in cannot compare col('Licence No.') (string) with 5 (integer)",
            ),
            (
                ward.between("a", "z"),
                "between cannot compare col('Ward') (int64) with 'a' (string)",
            ),
            (
                ir.col("Issued").gt(NAIVE_NOON),
                "gt cannot compare col('Issued') (timestamp[us, tz=America/Toronto]) "
                "with "
                "2026-01-01 12:00:00 (timestamp without a time zone): "
                "only one of them has a time zone",
            ),
            (
                ir.col("Cancel Date").eq(NAIVE_NOON),
                "eq cannot compare col('Cancel Date') (date32[day]) with "
                "2026-01-01 12:00:00 (timestamp without a time zone)",
            ),
        ],
        ids=str,
    )
    def test_incomparable_operands_raise_with_both_types(
        self, node: ir.Expr, message: str
    ) -> None:
        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check(node, SCHEMA)

        assert str(excinfo.value) == message

    @pytest.mark.parametrize(
        ("node", "family"),
        [
            (ir.col("Licence No.").matches("^B02"), TypeFamily.BOOLEAN),
            (ir.col("Licence No.").str_len(), TypeFamily.INTEGER),
            (untyped.matches("A"), TypeFamily.BOOLEAN),
            (untyped.str_len(), TypeFamily.INTEGER),
        ],
        ids=str,
    )
    def test_string_functions_accept_strings(
        self, node: ir.Expr, family: TypeFamily
    ) -> None:
        assert typecheck.check(node, SCHEMA) is family

    @pytest.mark.parametrize(
        ("node", "message"),
        [
            (ward.matches("^5"), "matches expects a string, but col('Ward') is int64"),
            (ward.str_len(), "str_len expects a string, but col('Ward') is int64"),
            (ir.lit(5).matches("5"), "matches expects a string, but lit(5) is integer"),
        ],
        ids=str,
    )
    def test_string_functions_reject_other_types(
        self, node: ir.Expr, message: str
    ) -> None:
        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check(node, SCHEMA)

        assert str(excinfo.value) == message

    @pytest.mark.parametrize(
        ("node", "family"),
        [
            (ir.is_duplicated(ir.col("Licence No."), ward), TypeFamily.BOOLEAN),
            (ir.n_unique(ir.col("Licence No.")), TypeFamily.INTEGER),
            (ir.minimum(ward), TypeFamily.INTEGER),
            (ir.minimum(ir.col("Cancel Date")), TypeFamily.DATE),
            (ir.maximum(ir.col("Issued")), TypeFamily.TIMESTAMP),
            (ir.maximum(untyped), TypeFamily.NULL),
            (ir.mean(ward), TypeFamily.FLOATING),
            (ir.mean(ir.col("Fee")), TypeFamily.FLOATING),
            (ir.mean(untyped), TypeFamily.FLOATING),
        ],
        ids=str,
    )
    def test_aggregation_families(self, node: ir.Node, family: TypeFamily) -> None:
        assert typecheck.check(node, SCHEMA) is family

    @pytest.mark.parametrize(
        ("node", "message"),
        [
            (
                ir.mean(ir.col("Licence No.")),
                "mean expects a number, but col('Licence No.') is string",
            ),
            (ir.mean(active), "mean expects a number, but col('Active') is bool"),
            (
                ir.minimum(ir.col("Tags")),
                "minimum expects an orderable value, but col('Tags') is list<item: "
                "string>",
            ),
            (
                ir.n_unique(ir.col("Tags")),
                "n_unique expects comparable values, but col('Tags') is list<item: "
                "string>",
            ),
            (
                ir.is_duplicated(ward, ir.col("Tags")),
                "is_duplicated expects comparable values, "
                "but col('Tags') is list<item: string>",
            ),
        ],
        ids=str,
    )
    def test_aggregation_type_errors(self, node: ir.Node, message: str) -> None:
        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check(node, SCHEMA)

        assert str(excinfo.value) == message


class TestCheckPredicate:
    @pytest.mark.parametrize(
        "node", [ward.is_null(), active, untyped, ward.gt(1) & active], ids=str
    )
    def test_boolean_conditions_pass_check_predicate(self, node: ir.Expr) -> None:
        typecheck.check_predicate(node, SCHEMA)

    @pytest.mark.parametrize(
        ("node", "message"),
        [
            (ward, "failing_rows expects a boolean, but col('Ward') is int64"),
            (ir.col("Phone").is_null(), "column 'Phone' not found"),
            (~ward, "~ expects a boolean, but col('Ward') is int64"),
        ],
        ids=str,
    )
    def test_rejects_non_boolean_conditions(self, node: ir.Expr, message: str) -> None:
        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check_predicate(node, SCHEMA)

        assert str(excinfo.value) == message


class TestCheckScope:
    @pytest.mark.parametrize(
        ("scope", "message", "error_type"),
        [
            (
                ir.col("quantity"),
                "where= expects a boolean, but col('quantity') is int64",
                ErrorType.INVALID_DEFINITION,
            ),
            (
                ir.col("nope").is_null(),
                "where=: column 'nope' not found",
                ErrorType.NOT_FOUND,
            ),
        ],
        ids=["not-boolean", "missing-column"],
    )
    def test_names_where_in_every_message_and_keeps_the_type(
        self, scope: ir.Expr, message: str, error_type: ErrorType
    ) -> None:
        schema = pa.schema([("quantity", pa.int64())])

        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check_scope(scope, schema)

        assert (str(excinfo.value), excinfo.value.error_type) == (message, error_type)


class TestCheckRows:
    def test_numbers_are_read_in_the_columns_family(self) -> None:
        schema = pa.schema([("price", pa.decimal128(5, 2))])

        resolved = typecheck.check_rows(ir.col("price").gt(1.5), schema)

        assert resolved == ir.col("price").gt(ir.lit(decimal.Decimal("1.5")))

    @pytest.mark.parametrize(
        ("where", "message", "error_type"),
        [
            (
                ir.col("day").is_null(),
                "where=: column 'day' not found",
                ErrorType.NOT_FOUND,
            ),
            (
                ir.col("quantity"),
                "where= expects a boolean, but col('quantity') is int64",
                ErrorType.INVALID_DEFINITION,
            ),
        ],
        ids=["missing-column", "not-boolean"],
    )
    def test_names_where_in_every_message_with_the_problems_type(
        self,
        where: ir.Expr,
        message: str,
        error_type: ErrorType,
    ) -> None:
        fields: list[tuple[str, pa.DataType]] = [
            ("quantity", pa.int64()),
            ("status", pa.string()),
        ]

        with pytest.raises(QuollaraError) as excinfo:
            typecheck.check_rows(where, pa.schema(fields))

        assert str(excinfo.value) == message
        assert error_type_of(excinfo.value) is error_type


class TestCheckPlan:
    def test_parse_reads_text_as_its_type(self) -> None:
        fields: dict[str, pa.DataType] = {"quantity": pa.string(), "n": pa.int64()}
        schema = pa.schema(fields)
        parsed = ir.col("quantity").parse(pa.int64())

        assert typecheck.check(parsed, schema) is typecheck.TypeFamily.INTEGER
        # It adds as the type it reads.
        assert typecheck.addition_type(parsed.add(ir.col("n")), schema) == pa.int64()
        with pytest.raises(IRTypeError, match="parse expects a string"):
            typecheck.check(ir.col("n").parse(pa.int64()), schema)

    def test_resolves_metrics_conditions_and_scopes_and_keeps_errors(
        self,
    ) -> None:
        fields: list[tuple[str, pa.DataType]] = [
            ("x", pa.decimal128(10, 2)),
            ("i", pa.int64()),
        ]
        schema = pa.schema(fields)
        x = ir.col("x")
        plan = Plan(
            metrics={
                "ok": ir.count_where(x.gt(0.01)),
                "bad": ir.count_where(x.eq(ir.col("i"))),
            },
            failing_rows={"cond": x.is_in([0.01, 2])},
            failing_rows_limit=3,
            scopes={"ok": x.between(0, 100.0), "cond": x.le(10.0)},
        )

        checked = typecheck.check_plan(plan, schema)

        assert checked.plan == Plan(
            metrics={"ok": ir.count_where(x.gt(Decimal("0.01")))},
            failing_rows={"cond": x.is_in([Decimal("0.01"), Decimal("2")])},
            failing_rows_limit=3,
            scopes={
                "ok": x.between(Decimal("0"), Decimal("100.0")),
                "cond": x.le(Decimal("10.0")),
            },
        )
        assert list(checked.errors) == ["bad"]
        assert "columns of different number types" in str(checked.errors["bad"])

    def test_bound_order_after_resolution_is_an_isolated_plan_error(self) -> None:
        schema = pa.schema([("x", pa.decimal128(20, 18))])
        node = ir.col("x").between(Decimal("0.100000000000000001"), 0.1)
        plan = Plan(metrics={"bad": ir.count_where(node), "ok": ir.row_count()})

        checked = typecheck.check_plan(plan, schema)

        assert checked.plan == Plan(metrics={"ok": ir.row_count()})
        assert messages(checked.errors) == {
            "bad": "between bounds are reversed: 0.100000000000000001 is greater "
            "than 0.1"
        }

    def test_keeps_a_well_typed_plan_whole(self) -> None:
        plan = Plan(
            metrics={"rows": ir.row_count(), "big": ir.count_where(QUANTITY.gt(9))},
            failing_rows={"cond": QUANTITY.gt(9)},
            failing_rows_limit=5,
            scopes={"big": PAID, "cond": PAID},
        )

        checked = typecheck.check_plan(plan, ORDERS)

        assert checked.plan == plan
        assert checked.errors == {}

    def test_leaves_out_ill_typed_metrics_and_conditions(self) -> None:
        plan = Plan(
            metrics={"ok": ir.row_count(), "bad": ir.count_where(STATUS.gt(1))},
            failing_rows={"bad_cond": QUANTITY, "gone": ir.col("nope").is_null()},
            scopes={"bad": PAID},
        )

        checked = typecheck.check_plan(plan, ORDERS)

        assert checked.plan == Plan(metrics={"ok": ir.row_count()})
        assert typed(checked.errors) == {
            "bad": (
                ErrorType.INVALID_DEFINITION,
                "gt cannot compare col('status') (string) with 1 (integer)",
            ),
            "bad_cond": (
                ErrorType.INVALID_DEFINITION,
                "failing_rows expects a boolean, but col('quantity') is int64",
            ),
            "gone": (ErrorType.NOT_FOUND, "column 'nope' not found"),
        }

    def test_a_broken_scope_is_the_error_of_every_key_it_limits(self) -> None:
        broken = ir.col("nope").eq("x")
        plan = Plan(
            metrics={
                "own_ok": ir.row_count(),
                "own_broken": ir.count_where(STATUS.gt(1)),
                "unscoped": ir.row_count(),
            },
            failing_rows={"cond": QUANTITY.gt(9)},
            scopes={"own_ok": broken, "own_broken": broken, "cond": broken},
        )

        checked = typecheck.check_plan(plan, ORDERS)

        # The filter's message replaces the key's own: a filter that cannot be
        # computed leaves nothing to compute.
        problem = (ErrorType.NOT_FOUND, "where=: column 'nope' not found")
        assert typed(checked.errors) == {
            "own_ok": problem,
            "own_broken": problem,
            "cond": problem,
        }
        assert checked.plan == Plan(metrics={"unscoped": ir.row_count()})

    def test_isolates_what_is_not_ir_in_a_hand_built_plan(self) -> None:
        plan = Plan(
            metrics={"odd": "not IR", "rows": ir.row_count()},  # type: ignore[dict-item]
            scopes={"rows": "not IR either"},  # type: ignore[dict-item]
        )

        checked = typecheck.check_plan(plan, ORDERS)

        assert checked.plan == Plan(metrics={})
        # Only the class of another library's error is said.
        assert messages(checked.errors) == {
            "odd": "could not type-check (TypeError)",
            "rows": "where=: could not type-check (TypeError)",
        }
        assert isinstance(checked.errors["odd"].__cause__, TypeError)

    def test_completed_adds_the_keys_left_out_to_what_was_computed(self) -> None:
        plan = Plan(metrics={"ok": ir.row_count(), "bad": ir.count(ir.col("nope"))})
        checked = typecheck.check_plan(plan, ORDERS)

        result = checked.completed(ComputeResult(row_count=3, values={"ok": 3}))

        assert (result.row_count, result.values) == (3, {"ok": 3})
        assert messages(result.errors) == {"bad": "column 'nope' not found"}
        assert result.errors["bad"] is checked.errors["bad"]


class TestResolve:
    @pytest.mark.parametrize(
        ("schema", "unit_roundoff"),
        [
            (pa.schema([("a", pa.float64()), ("b", pa.float64())]), 2.0**-53),
            (pa.schema([("a", pa.float64()), ("b", pa.float32())]), 2.0**-24),
        ],
        ids=["float64", "float32"],
    )
    def test_near_of_floats_gets_the_values_it_adds_and_their_rounding_unit(
        self, schema: pa.Schema, unit_roundoff: float
    ) -> None:
        a, b = ir.col("a"), ir.col("b")

        resolved = typecheck.resolve((a + b + a).near(b), schema)

        assert resolved == ir.Near(
            a + b + a, b, rounding=(a, b, a, b), unit_roundoff=unit_roundoff
        )

    @pytest.mark.parametrize(
        "dtype", [pa.int64(), pa.decimal128(7, 2)], ids=["int", "decimal"]
    )
    def test_near_of_exact_numbers_is_eq(self, dtype: pa.DataType) -> None:
        a, b = ir.col("a"), ir.col("b")
        schema = pa.schema([("a", dtype), ("b", dtype)])

        resolved: ir.Expr = typecheck.resolve((a + b).near(a), schema)

        assert resolved == (a + b).eq(a)

    @pytest.mark.parametrize("literal_first", [False, True])
    def test_near_reads_a_literal_as_a_float(self, literal_first: bool) -> None:
        column = ir.col("x")
        node = (
            ir.lit(1).near(column, within=0.1)
            if literal_first
            else column.near(1, within=0.1)
        )
        resolved = typecheck.resolve(node, pa.schema([("x", pa.float32())]))

        one = ir.lit(1.0)
        left, right = (one, column) if literal_first else (column, one)
        assert resolved == ir.Near(
            left, right, 0.1, rounding=(left, right), unit_roundoff=2.0**-24
        )
        assert ir.referenced_columns(resolved) == ("x",)

    @pytest.mark.parametrize(
        ("dtype", "value", "expected"),
        [
            (pa.int32(), 5, 5),
            (pa.int64(), 5.0, 5),
            (pa.int64(), -5.0, -5),
            (pa.int64(), Decimal("5.00"), 5),
            (pa.int64(), Decimal("-5"), -5),
            (pa.float32(), 1.5, 1.5),
            (pa.float64(), float("inf"), float("inf")),
            (pa.float64(), 0, 0.0),
            (pa.float64(), 2**53, float(2**53)),
            (pa.float64(), -(2**53), -float(2**53)),
            (pa.float64(), 2**53 + 2, float(2**53 + 2)),
            (pa.float64(), 2**100, float(2**100)),
            (pa.float64(), Decimal("0.5"), 0.5),
            (pa.float64(), Decimal("-1.25"), -1.25),
            (pa.decimal128(10, 2), Decimal("0.010"), Decimal("0.010")),
            (pa.decimal128(10, 2), 5, Decimal("5")),
            (pa.decimal128(10, 2), 0.01, Decimal("0.01")),
            (pa.decimal128(10, 2), -0.0, Decimal("-0.0")),
            (pa.decimal128(10, 2), 1e-20, Decimal("1e-20")),
            (pa.dictionary(pa.int32(), pa.float64()), 5, 5.0),
        ],
        ids=str,
    )
    @pytest.mark.parametrize("literal_first", [False, True])
    def test_numbers_are_read_in_the_other_operands_family(
        self,
        dtype: pa.DataType,
        value: ir.LiteralValue,
        expected: ir.LiteralValue,
        literal_first: bool,
    ) -> None:
        schema = pa.schema([("x", dtype)])
        original = (
            ir.lit(value).eq(ir.col("x")) if literal_first else ir.col("x").eq(value)
        )

        assert typecheck.check(original, schema) is TypeFamily.BOOLEAN
        resolved = typecheck.resolve(original, schema)

        literal = resolved.left if literal_first else resolved.right
        assert isinstance(literal, ir.Lit)
        assert type(literal.value) is type(expected)
        assert literal.value == expected
        assert typecheck.resolve(resolved, schema) == resolved
        unchanged = original.left if literal_first else original.right
        assert unchanged == ir.lit(value)

    @pytest.mark.parametrize("operator", list(ir.CompareOp))
    def test_every_comparison_operator_resolves_literals(
        self, operator: ir.CompareOp
    ) -> None:
        node = ir.Compare(operator, ir.col("x"), ir.lit(0.01))

        assert typecheck.resolve(node, pa.schema([("x", pa.decimal128(10, 2))])) == (
            ir.Compare(operator, ir.col("x"), ir.lit(Decimal("0.01")))
        )

    @pytest.mark.parametrize(
        ("dtype", "node", "message"),
        [
            (
                pa.int64(),
                ir.col("score").between(0, 99.5),
                "between cannot compare col('score') (int64) with 99.5 (floating): "
                "it is not a whole number; write a whole number, such as 99 or 100",
            ),
            (
                pa.int64(),
                ir.col("score").is_in([0, Decimal("-1.5")]),
                "is_in cannot compare col('score') (int64) with -1.5 (decimal): "
                "it is not a whole number; write a whole number, such as -2 or -1",
            ),
            (
                pa.float64(),
                ir.col("score").lt(2**53 + 1),
                "lt cannot compare col('score') (double) with 9007199254740993 "
                "(integer): a double cannot hold it exactly; "
                "declare the column as an integer or a decimal",
            ),
            (
                pa.float64(),
                ir.lit(Decimal("0.1")).eq(ir.col("score")),
                "eq cannot compare 0.1 (decimal) with col('score') (double): "
                "a double cannot hold it exactly; write it as a float, 0.1",
            ),
        ],
        ids=str,
    )
    def test_unreadable_numbers_quote_the_expression_and_advice(
        self, dtype: pa.DataType, node: ir.Expr, message: str
    ) -> None:
        schema = pa.schema([("score", dtype)])

        with pytest.raises(IRTypeError) as excinfo:
            typecheck.check(node, schema)

        assert str(excinfo.value) == message
        with pytest.raises(IRTypeError) as excinfo:
            typecheck.resolve(node, schema)

        assert str(excinfo.value) == message

    @pytest.mark.parametrize("dtype", [pa.int64(), pa.decimal128(10, 2)])
    @pytest.mark.parametrize("value", [float("inf"), -float("inf")])
    def test_nonfinite_float_cannot_be_read_as_an_integer_or_decimal(
        self, dtype: pa.DataType, value: float
    ) -> None:
        schema = pa.schema([("x", dtype)])

        with pytest.raises(
            IRTypeError, match=r"it is not finite; write a finite number$"
        ):
            typecheck.check(ir.col("x").eq(value), schema)

    @pytest.mark.parametrize(
        "value", [10**400, Decimal("1e400"), Decimal("1e-400")], ids=str
    )
    def test_float_overflow_and_underflow_are_type_errors(
        self,
        value: int | Decimal,
    ) -> None:
        with pytest.raises(IRTypeError, match="a double cannot hold it exactly;"):
            typecheck.check(ir.col("x").eq(value), pa.schema([("x", pa.float64())]))

    def test_nested_comparisons_resolve_in_tuples_aggregations_and_expressions(
        self,
    ) -> None:
        schema = pa.schema([("x", pa.decimal128(10, 2))])
        x = ir.col("x")
        node = ir.count_where(
            ir.count_true(~x.between(0.01, 100), x.is_in([0.1, 1])).add(1).gt(2.0)
            | x.add(Decimal("1.00")).lt(0.5)
        )

        resolved = typecheck.resolve(node, schema)

        assert resolved == ir.count_where(
            ir.count_true(
                ~x.between(Decimal("0.01"), Decimal("100")),
                x.is_in([Decimal("0.1"), Decimal("1")]),
            )
            .add(1)
            .gt(2)
            | x.add(Decimal("1.00")).lt(Decimal("0.5"))
        )

    @pytest.mark.parametrize("value", [0, 0.5, float("inf"), Decimal("0.1")])
    def test_untyped_columns_keep_literals_as_written(
        self, value: ir.LiteralValue
    ) -> None:
        schema = pa.schema([("x", pa.null())])
        node = ir.col("x").eq(value)

        assert typecheck.check(node, schema) is TypeFamily.BOOLEAN
        assert typecheck.resolve(node, schema) == node


class TestAdditionType:
    @pytest.mark.parametrize(
        ("a", "b", "expected"),
        [
            (pa.int8(), pa.int32(), pa.int64()),
            (pa.int64(), pa.null(), pa.int64()),
            (pa.null(), pa.null(), pa.int64()),
            (pa.float32(), pa.float64(), pa.float64()),
            (pa.decimal128(10, 2), pa.decimal128(8, 2), pa.decimal128(11, 2)),
            (pa.null(), pa.decimal128(5, 2), pa.decimal128(6, 2)),
        ],
    )
    def test_addition_has_a_portable_physical_type(
        self, a: pa.DataType, b: pa.DataType, expected: pa.DataType
    ) -> None:
        schema = pa.schema([("a", a), ("b", b)])
        expr = ir.col("a") + ir.col("b")
        assert typecheck.addition_type(expr, schema) == expected
        assert typecheck.check(expr, schema) is typecheck.family_of(expected)

    @pytest.mark.parametrize(
        ("a", "b", "message"),
        [
            (pa.int64(), pa.float64(), "implicit mixed"),
            (pa.int64(), pa.decimal128(10, 0), "implicit mixed"),
            (pa.uint64(), pa.uint64(), "signed integers"),
            (pa.float16(), pa.float32(), "Float32/Float64"),
            (pa.decimal256(20, 2), pa.decimal128(20, 2), "decimal128"),
            (pa.decimal128(10, 1), pa.decimal128(10, 2), "same nonnegative scale"),
            (pa.decimal128(10, -1), pa.decimal128(10, -1), "same nonnegative scale"),
            (pa.decimal128(38, 2), pa.decimal128(5, 2), "precision 39"),
            (pa.string(), pa.string(), "expects a number"),
        ],
    )
    def test_unsupported_additions_fail_before_execution(
        self, a: pa.DataType, b: pa.DataType, message: str
    ) -> None:
        with pytest.raises(IRTypeError, match=message):
            typecheck.check(ir.col("a") + ir.col("b"), pa.schema([("a", a), ("b", b)]))

    def test_nested_decimal_additions_reserve_a_carry_digit_at_each_step(self) -> None:
        a = ir.col("a")
        schema = pa.schema([("a", pa.decimal128(36, 2))])
        assert typecheck.addition_type((a + a) + a, schema) == pa.decimal128(38, 2)
        with pytest.raises(IRTypeError, match="precision 39"):
            typecheck.check(((a + a) + a) + a, schema)

    @pytest.mark.parametrize("literal", [2**63, -(2**63) - 1, Decimal("1E+38")])
    def test_out_of_range_literals_are_rejected(self, literal: int | Decimal) -> None:
        with pytest.raises(IRTypeError, match="literals must fit"):
            typecheck.check(ir.lit(literal) + literal, pa.schema([]))


class TestListPredicates:
    @pytest.mark.parametrize("method", ["list_all", "list_any"])
    @pytest.mark.parametrize(
        "dtype", [pa.int64(), pa.null(), pa.struct([("a", pa.int64())])]
    )
    def test_rejects_non_list_operands(self, method: str, dtype: pa.DataType) -> None:
        node = getattr(ir.col("x"), method)(lambda item: item.is_not_null())
        with pytest.raises(IRTypeError, match="expects a list"):
            typecheck.check(node, pa.schema([("x", dtype)]))

    @pytest.mark.parametrize("method", ["list_all", "list_any"])
    def test_rejects_non_boolean_bodies(self, method: str) -> None:
        node = getattr(ir.col("x"), method)(lambda item: item)
        with pytest.raises(IRTypeError, match="boolean"):
            typecheck.check(node, pa.schema([("x", pa.list_(pa.int64()))]))

    def test_rejects_windows_inside_element_scope(self) -> None:
        node = ir.col("x").list_all(lambda x: ir.is_duplicated(x))
        with pytest.raises(IRTypeError, match="window operations"):
            typecheck.check(node, pa.schema([("x", pa.list_(pa.int64()))]))

    def test_rejects_free_elements_and_unknown_struct_members(self) -> None:
        with pytest.raises(IRTypeError, match="outside"):
            typecheck.check(ir.Element(), pa.schema([]))
        node = ir.col("x").list_any(lambda item: item.field("absent").gt(0))
        with pytest.raises(IRTypeError, match="not found"):
            typecheck.check(
                node, pa.schema([("x", pa.list_(pa.struct([("a", pa.int64())])))])
            )

    def test_resolves_literals_in_nested_decimal_element_scope(self) -> None:
        schema = pa.schema([("x", pa.list_(pa.list_(pa.decimal128(10, 2))))])
        node = ir.col("x").list_all(
            lambda outer: outer.list_any(lambda inner: inner.eq(0.1))
        )
        resolved = typecheck.resolve(node, schema)
        literals = [n.value for n in ir.walk(resolved) if isinstance(n, ir.Lit)]
        assert literals == [Decimal("0.1")]
        assert isinstance(literals[0], Decimal)
        assert typecheck.check(resolved, schema) == typecheck.TypeFamily.BOOLEAN
