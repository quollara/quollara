import dataclasses
import datetime
import decimal
import inspect

import pyarrow as pa
import pytest

from quollara.core import ir, typecheck
from quollara.core.errors import IRTypeError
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
ward, active, untyped = ir.col("Ward"), ir.col("Active"), ir.col("Untyped")
CONCRETE_NODES = [
    node
    for _, node in inspect.getmembers(ir, inspect.isclass)
    if issubclass(node, ir.Node)
    and dataclasses.is_dataclass(node)
    and node not in (ir.Node, ir.Expr, ir.Agg)
]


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
def test_family_of_arrow_types(arrow_type: pa.DataType, family: TypeFamily) -> None:
    assert typecheck.family_of(arrow_type) is family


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
    node: ir.Node, family: TypeFamily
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
    node: ir.Node, message: str
) -> None:
    with pytest.raises(IRTypeError) as excinfo:
        typecheck.check(node, SCHEMA)

    assert str(excinfo.value) == message


def test_duplicate_column_names_are_ambiguous() -> None:
    schema = pa.schema([("Licence No.", pa.string()), ("Licence No.", pa.string())])

    with pytest.raises(IRTypeError) as excinfo:
        typecheck.check(ir.count(ir.col("Licence No.")), schema)

    assert str(excinfo.value) == (
        "column 'Licence No.' is ambiguous: the dataset has 2 columns with that name"
    )


def test_node_without_a_type_rule_raises() -> None:
    @dataclasses.dataclass(frozen=True, slots=True)
    class Unknown(ir.Expr):
        pass

    with pytest.raises(IRTypeError, match="IR node 'Unknown' has no type rule"):
        typecheck.check(ir.count_where(Unknown()), SCHEMA)


@pytest.mark.parametrize("node_type", CONCRETE_NODES, ids=lambda n: n.__name__)
def test_every_node_defined_in_the_ir_has_a_type_rule(
    node_type: type[ir.Node],
) -> None:
    assert typecheck.has_rule(node_type)


UTC_NOON = datetime.datetime(2026, 1, 1, 12, tzinfo=datetime.UTC)
NAIVE_NOON = datetime.datetime(2026, 1, 1, 12)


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
def test_literal_families(value: object, family: TypeFamily) -> None:
    assert typecheck.literal_family(value) is family  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "node",
    [
        ward.ge(1),
        ward.ge(1.5),
        ward.eq(ir.col("Score")),
        ir.col("Fee").lt(10),
        ir.col("Score").gt(decimal.Decimal("2.5")),
        ir.col("Licence No.").lt("B"),
        active.eq(False),
        ir.col("Cancel Date").ge(datetime.date(2026, 1, 1)),
        ir.col("Issued").gt(UTC_NOON),
        ir.col("Created").gt(NAIVE_NOON),
        untyped.eq("anything"),
        ward.is_in([1, 2.5, decimal.Decimal("3")]),
        ward.is_in([]),
        ir.col("Licence No.").between("A", "C"),
    ],
    ids=str,
)
def test_comparable_operands_are_accepted(node: ir.Expr) -> None:
    assert typecheck.check(node, SCHEMA) is TypeFamily.BOOLEAN


@pytest.mark.parametrize(
    ("node", "message"),
    [
        (ward.ge("1"), "ge cannot compare col('Ward') (int64) with '1' (string)"),
        (ward.eq(True), "eq cannot compare col('Ward') (int64) with True (boolean)"),
        (
            ward.eq(ir.col("Licence No.")),
            "eq cannot compare col('Ward') (int64) with col('Licence No.') (string)",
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
            "gt cannot compare col('Issued') (timestamp[us, tz=America/Toronto]) with "
            "datetime.datetime(2026, 1, 1, 12, 0) (timestamp without a time zone): "
            "only one of them has a time zone",
        ),
        (
            ir.col("Cancel Date").eq(NAIVE_NOON),
            "eq cannot compare col('Cancel Date') (date32[day]) with "
            "datetime.datetime(2026, 1, 1, 12, 0) (timestamp without a time zone)",
        ),
    ],
    ids=str,
)
def test_incomparable_operands_raise_with_both_types(
    node: ir.Expr, message: str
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
def test_string_functions_accept_strings(node: ir.Expr, family: TypeFamily) -> None:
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
def test_string_functions_reject_other_types(node: ir.Expr, message: str) -> None:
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
def test_aggregation_families(node: ir.Node, family: TypeFamily) -> None:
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
            "minimum expects an orderable value, but col('Tags') is list<item: string>",
        ),
        (
            ir.n_unique(ir.col("Tags")),
            "n_unique expects comparable values, but col('Tags') is list<item: string>",
        ),
        (
            ir.is_duplicated(ward, ir.col("Tags")),
            "is_duplicated expects comparable values, "
            "but col('Tags') is list<item: string>",
        ),
    ],
    ids=str,
)
def test_aggregation_type_errors(node: ir.Node, message: str) -> None:
    with pytest.raises(IRTypeError) as excinfo:
        typecheck.check(node, SCHEMA)

    assert str(excinfo.value) == message


@pytest.mark.parametrize(
    "node", [ward.is_null(), active, untyped, ward.gt(1) & active], ids=str
)
def test_boolean_conditions_pass_check_predicate(node: ir.Expr) -> None:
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
def test_check_predicate_rejects_non_boolean_conditions(
    node: ir.Expr, message: str
) -> None:
    with pytest.raises(IRTypeError) as excinfo:
        typecheck.check_predicate(node, SCHEMA)

    assert str(excinfo.value) == message


@pytest.mark.parametrize(
    ("scope", "message"),
    [
        (ir.col("quantity"), "where= expects a boolean, but col('quantity') is int64"),
        (ir.col("nope").is_null(), "where=: column 'nope' not found"),
    ],
    ids=["not-boolean", "missing-column"],
)
def test_check_scope_names_where_in_every_message(scope: ir.Expr, message: str) -> None:
    schema = pa.schema([("quantity", pa.int64())])

    with pytest.raises(IRTypeError) as excinfo:
        typecheck.check_scope(scope, schema)

    assert str(excinfo.value) == message


ORDER_FIELDS: list[tuple[str, pa.DataType]] = [
    ("quantity", pa.int64()),
    ("status", pa.string()),
]
ORDERS = pa.schema(ORDER_FIELDS)
QUANTITY, STATUS = ir.col("quantity"), ir.col("status")
PAID = STATUS.eq("paid")


def test_check_plan_keeps_a_well_typed_plan_whole() -> None:
    plan = Plan(
        metrics={"rows": ir.row_count(), "big": ir.count_where(QUANTITY.gt(9))},
        failing_rows={"cond": QUANTITY.gt(9)},
        failing_rows_limit=5,
        scopes={"big": PAID, "cond": PAID},
    )

    checked = typecheck.check_plan(plan, ORDERS)

    assert checked.plan == plan
    assert checked.errors == {}


def test_check_plan_leaves_out_ill_typed_metrics_and_conditions() -> None:
    plan = Plan(
        metrics={"ok": ir.row_count(), "bad": ir.count_where(STATUS.gt(1))},
        failing_rows={"bad_cond": QUANTITY, "gone": ir.col("nope").is_null()},
        scopes={"bad": PAID},
    )

    checked = typecheck.check_plan(plan, ORDERS)

    assert checked.plan == Plan(metrics={"ok": ir.row_count()})
    assert checked.errors == {
        "bad": "gt cannot compare col('status') (string) with 1 (integer)",
        "bad_cond": "failing_rows expects a boolean, but col('quantity') is int64",
        "gone": "column 'nope' not found",
    }


def test_a_broken_scope_is_the_error_of_every_key_it_limits() -> None:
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
    message = "where=: column 'nope' not found"
    assert checked.errors == {"own_ok": message, "own_broken": message, "cond": message}
    assert checked.plan == Plan(metrics={"unscoped": ir.row_count()})


def test_check_plan_isolates_what_is_not_ir_in_a_hand_built_plan() -> None:
    plan = Plan(
        metrics={"odd": "not IR", "rows": ir.row_count()},  # type: ignore[dict-item]
        scopes={"rows": "not IR either"},  # type: ignore[dict-item]
    )

    checked = typecheck.check_plan(plan, ORDERS)

    assert checked.plan == Plan(metrics={})
    assert checked.errors["odd"].startswith("could not type-check: ")
    assert checked.errors["rows"].startswith("where=: could not type-check: ")


def test_completed_adds_the_keys_left_out_to_what_was_computed() -> None:
    plan = Plan(metrics={"ok": ir.row_count(), "bad": ir.count(ir.col("nope"))})
    checked = typecheck.check_plan(plan, ORDERS)

    result = checked.completed(ComputeResult(row_count=3, values={"ok": 3}))

    assert result == ComputeResult(
        row_count=3, values={"ok": 3}, errors={"bad": "column 'nope' not found"}
    )
