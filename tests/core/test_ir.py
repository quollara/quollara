import dataclasses
import datetime
import decimal
import itertools
import math
import zoneinfo
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from conformance.strategies import (
    aggregations,
)
from hypothesis import given

from quollara.core import ir
from quollara.core.words import in_words

BUILDERS = {
    "col": ir.col,
    "lit": ir.lit,
    "row_count": ir.row_count,
    "count": ir.count,
    "count_where": ir.count_where,
    "is_duplicated": ir.is_duplicated,
    "n_unique": ir.n_unique,
    "minimum": ir.minimum,
    "maximum": ir.maximum,
    "mean": ir.mean,
    "datetime": datetime,
    "zoneinfo": zoneinfo,
    "Decimal": decimal.Decimal,
}


a, b, c = ir.col("a"), ir.col("b"), ir.col("c")


class TestNodes:
    @pytest.mark.parametrize(
        "misuse",
        [
            lambda p, q: p and q,
            lambda p, q: p or q,
            lambda p, q: not p,
            lambda p, q: bool(q),
        ],
        ids=["and", "or", "not", "bool"],
    )
    def test_truth_testing_raises_type_error(
        self,
        misuse: Callable[[ir.Expr, ir.Agg], object],
    ) -> None:
        with pytest.raises(TypeError, match="no truth value"):
            misuse(ir.col("a").is_null(), ir.row_count())

    def test_are_immutable(self) -> None:
        a = ir.col("a")

        with pytest.raises(dataclasses.FrozenInstanceError):
            a.name = "b"  # type: ignore[misc]

    def test_compare_and_hash_by_value(self) -> None:
        def build() -> ir.CountWhere:
            return ir.count_where(ir.col("a").is_null() & ir.col("b").is_not_null())

        first, second = build(), build()

        assert first is not second
        assert first == second
        assert hash(first) == hash(second)
        assert len({first, second}) == 1
        assert first != ir.count_where(ir.col("a").is_null())

    def test_differ_by_type_even_with_equal_fields(self) -> None:
        a = ir.col("a")
        nodes: list[ir.Node] = [ir.IsNull(a), ir.Not(a), ir.Count(a), ir.CountWhere(a)]

        for left, right in itertools.combinations(nodes, 2):
            assert left != right

    @pytest.mark.parametrize(
        ("node", "text"),
        [
            (ir.col("Licence No."), "col('Licence No.')"),
            (a.is_null(), "col('a').is_null()"),
            (a.is_not_null(), "col('a').is_not_null()"),
            (~a, "~col('a')"),
            (~~a, "~~col('a')"),
            (a & b, "col('a') & col('b')"),
            (a & b | c, "(col('a') & col('b')) | col('c')"),
            (a | (b & c), "col('a') | (col('b') & col('c'))"),
            (~(a & b), "~(col('a') & col('b'))"),
            ((~a).is_null(), "(~col('a')).is_null()"),
            ((~a).is_not_null(), "(~col('a')).is_not_null()"),
            ((a | b).is_null(), "(col('a') | col('b')).is_null()"),
            (a.eq(1), "col('a').eq(1)"),
            (a.ne(1.5), "col('a').ne(1.5)"),
            (a.lt("x"), "col('a').lt('x')"),
            (a.le(True), "col('a').le(True)"),
            (a.gt(decimal.Decimal("1.50")), "col('a').gt(Decimal('1.50'))"),
            (
                a.ge(datetime.date(2026, 10, 19)),
                "col('a').ge(datetime.date(2026, 10, 19))",
            ),
            (
                a.eq(datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)),
                "col('a').eq(datetime.datetime(2026, 1, 1, 0, 0, "
                "tzinfo=datetime.timezone.utc))",
            ),
            (a.lt(float("inf")), "col('a').lt(float('inf'))"),
            (a.eq(b), "col('a').eq(col('b'))"),
            (ir.lit(5).eq(a), "lit(5).eq(col('a'))"),
            ((~a).eq(True), "(~col('a')).eq(True)"),
            (a.is_in(["A", "B"]), "col('a').is_in(['A', 'B'])"),
            (a.is_in([]), "col('a').is_in([])"),
            (a.between(1, 25), "col('a').between(1, 25)"),
            (a.matches("^M5V"), "col('a').matches('^M5V')"),
            (ir.is_duplicated(a), "is_duplicated(col('a'))"),
            (ir.is_duplicated(a, b), "is_duplicated(col('a'), col('b'))"),
            (ir.n_unique(a), "n_unique(col('a'))"),
            (ir.minimum(a), "minimum(col('a'))"),
            (ir.maximum(a), "maximum(col('a'))"),
            (ir.mean(a), "mean(col('a'))"),
            (a.str_len().ge(3), "col('a').str_len().ge(3)"),
            ((a & b).matches("x"), "(col('a') & col('b')).matches('x')"),
            (ir.row_count(), "row_count()"),
            (ir.count(a), "count(col('a'))"),
            (
                ir.count_where(a.is_null() & b.is_not_null()),
                "count_where(col('a').is_null() & col('b').is_not_null())",
            ),
        ],
        ids=str,
    )
    def test_str_renders_builder_code_that_rebuilds_the_node(
        self, node: ir.Node, text: str
    ) -> None:
        assert str(node) == text
        assert eval(text, BUILDERS) == node

    def test_repr_keeps_the_dataclass_form(self) -> None:
        assert (
            repr(a.is_null()) == "IsNull(operand=Col(name='a'), nan_is_missing=False)"
        )

    def test_builders_render_walk_validate_and_hash(self) -> None:
        a, b = ir.col("a"), ir.col("b")
        total = a + b
        assert total == a.add(b) == ir.Add(a, b)
        assert 1 + a == ir.lit(1).add(a)
        assert str(total.eq(3)) == "col('a').add(col('b')).eq(3)"
        date = a.is_valid_date()
        assert str(date) == "col('a').is_valid_date(format='%Y-%m-%d')"
        assert in_words(date) == "a is a date written YYYY-MM-DD"
        count = ir.count_true(date, b.is_null())
        assert str(count) == (
            "count_true(col('a').is_valid_date(format='%Y-%m-%d'), col('b').is_null())"
        )
        assert ir.referenced_columns(count) == ("a", "b")
        assert list(ir.walk(count)) == [count, date, a, b.is_null(), b]
        ir.validate(count)
        assert hash(count) == hash(ir.count_true(date, b.is_null()))

    @pytest.mark.parametrize(
        ("written", "built", "text"),
        [
            (a - b, ir.Sub(a, b), "col('a').sub(col('b'))"),
            (2 - a, ir.Sub(ir.lit(2), a), "lit(2).sub(col('a'))"),
            (a * b, ir.Mul(a, b), "col('a').mul(col('b'))"),
            (2 * a, ir.Mul(ir.lit(2), a), "lit(2).mul(col('a'))"),
            (a / b, ir.Div(a, b), "col('a').div(col('b'))"),
            (1 / a, ir.Div(ir.lit(1), a), "lit(1).div(col('a'))"),
            (-a, ir.Neg(a), "col('a').neg()"),
            (abs(a), ir.Abs(a), "col('a').abs()"),
            (
                abs(a - b * c),
                ir.Abs(ir.Sub(a, ir.Mul(b, c))),
                "col('a').sub(col('b').mul(col('c'))).abs()",
            ),
        ],
        ids=["sub", "rsub", "mul", "rmul", "div", "rdiv", "neg", "abs", "nested"],
    )
    def test_arithmetic_operators_build_nodes_that_render_as_builders(
        self, written: ir.Expr, built: ir.Expr, text: str
    ) -> None:
        assert written == built
        assert str(written) == text
        assert eval(text, BUILDERS) == written
        ir.validate(written)

    @given(metric=aggregations)
    def test_rendering_rebuilds_the_same_tree(self, metric: ir.Agg) -> None:
        assert eval(str(metric), BUILDERS) == metric


class TestExpr:
    def test_presence_predicates_require_a_boolean_nan_policy(self) -> None:
        with pytest.raises(TypeError, match="nan_is_missing must be a bool"):
            ir.IsNull(a, nan_is_missing="false")  # type: ignore[arg-type]

    def test_null_tests_build_expected_trees(self) -> None:
        a = ir.col("a")

        assert a.is_null() == ir.IsNull(a)
        assert a.is_not_null() == ir.Not(ir.IsNull(a))

    def test_navigation_composes_and_roundtrips_builder_code(self) -> None:
        path = ir.col("root").field("a.b").list_get(-1).field("leaf")
        assert str(path) == "col('root').field('a.b').list_get(-1).field('leaf')"
        assert eval(str(path), BUILDERS) == path
        assert ir.referenced_columns(path) == ("root",)
        assert ir.referenced_values(path) == (path,)
        assert eval(str(path.list_len()), BUILDERS) == path.list_len()
        ir.validate(path)
        assert hash(path) == hash(
            ir.col("root").field("a.b").list_get(-1).field("leaf")
        )

    def test_boolean_operators_build_expected_trees(self) -> None:
        p, q = ir.col("a").is_null(), ir.col("b").is_null()

        assert (p & q) == ir.And(p, q)
        assert (p | q) == ir.Or(p, q)
        assert ~p == ir.Not(p)

    def test_and_binds_tighter_than_or(self) -> None:
        p, q, r = (ir.col(name).is_null() for name in "abc")

        assert (p & q | r) == ir.Or(ir.And(p, q), r)
        assert (p | q & r) == ir.Or(p, ir.And(q, r))

    @pytest.mark.parametrize("operand", [True, 1, "a", None, ir.row_count()])
    def test_combining_with_non_expression_raises_type_error(
        self, operand: object
    ) -> None:
        p = ir.col("a").is_null()

        with pytest.raises(TypeError):
            _ = p & operand  # type: ignore[operator]
        with pytest.raises(TypeError):
            _ = p | operand  # type: ignore[operator]

    @pytest.mark.parametrize("op", list(ir.CompareOp))
    def test_comparison_methods_build_compare_nodes(self, op: ir.CompareOp) -> None:
        built = getattr(ir.col("Ward"), op.value)(5)

        assert built == ir.Compare(op, ir.col("Ward"), ir.Lit(5))

    def test_comparing_with_an_aggregation_raises_type_error(self) -> None:
        with pytest.raises(TypeError, match="cannot compare a row expression"):
            ir.col("Ward").eq(ir.row_count())  # type: ignore[arg-type]

    def test_near_builds_a_node_and_wraps_a_literal(self) -> None:
        assert a.near(0.3, within=1e-9) == ir.Near(a, ir.lit(0.3), 1e-9)

    def test_is_in_rejects_a_single_string_and_null_values(self) -> None:
        with pytest.raises(TypeError, match="not a string"):
            ir.col("Category").is_in("AB")
        with pytest.raises(ValueError, match="use is_null"):
            ir.col("Category").is_in(["A", None])  # type: ignore[list-item]


class TestNear:
    @pytest.mark.parametrize(
        "within",
        [True, False, "0.1", decimal.Decimal("0.1"), decimal.Decimal("NaN")],
        ids=["true", "false", "string", "decimal", "decimal-nan"],
    )
    def test_rejects_unsupported_tolerance_types(self, within: object) -> None:
        with pytest.raises(TypeError, match="int or float"):
            ir.Near(a, b, within)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "within",
        [-1, -0.1, math.nan, math.inf, -math.inf, 10**1000],
        ids=[
            "negative-int",
            "negative-float",
            "nan",
            "inf",
            "negative-inf",
            "overflow",
        ],
    )
    def test_rejects_invalid_numeric_tolerances(self, within: object) -> None:
        with pytest.raises(ValueError, match="finite, nonnegative int or float"):
            ir.Near(a, b, within)  # type: ignore[arg-type]

    @pytest.mark.parametrize("within", [0, 0.0, -0.0, 1, 0.005])
    def test_renders_builder_code_and_retains_operands(
        self, within: int | float
    ) -> None:
        node = (a + b).near(c, within=within)
        text = f"col('a').add(col('b')).near(col('c'), within={within!r})"

        assert str(node) == text
        assert eval(text, BUILDERS) == node
        assert ir.referenced_columns(node) == ("a", "b", "c")
        ir.validate(node)

    def test_without_within_it_means_float_rounding_alone(self) -> None:
        node = (a + b).near(c)

        assert str(node) == "col('a').add(col('b')).near(col('c'))"
        assert (node.within, node.tolerance, node.rounding, node.factor) == (
            None,
            0.0,
            (),
            0.0,
        )

    def test_the_factor_is_the_rounding_unit_for_each_value(self) -> None:
        node = ir.Near(a, b, rounding=(a, b, c), unit_roundoff=2.0**-24)

        assert node.factor == 3 * 2.0**-24

    def test_the_factor_counts_the_roundings_products_add(self) -> None:
        node = ir.Near(a, b, rounding=(a, b), unit_roundoff=2.0**-53, steps=3)

        assert node.factor == 5 * 2.0**-53

    @pytest.mark.parametrize(
        ("steps", "error"),
        [(-1, ValueError), (1.0, TypeError), (True, TypeError)],
        ids=["negative", "float", "bool"],
    )
    def test_rejects_steps_that_are_not_a_count(
        self, steps: object, error: type[Exception]
    ) -> None:
        with pytest.raises(error, match="near steps must be"):
            ir.Near(a, b, steps=steps)  # type: ignore[arg-type]

    @pytest.mark.parametrize("unit_roundoff", [1e-16, -(2.0**-53), 0.5])
    def test_rejects_any_other_rounding_unit(self, unit_roundoff: float) -> None:
        with pytest.raises(ValueError, match="unit_roundoff must be 0, 2"):
            ir.Near(a, b, unit_roundoff=unit_roundoff)


class TestBuilders:
    def test_builder_functions_create_nodes(self) -> None:
        a = ir.col("a")

        assert a == ir.Col("a")
        assert ir.row_count() == ir.RowCount()
        assert ir.count(a) == ir.Count(a)
        assert ir.count_where(a.is_null()) == ir.CountWhere(ir.IsNull(a))

    def test_is_duplicated_needs_an_operand(self) -> None:
        with pytest.raises(ValueError, match="at least one expression"):
            ir.is_duplicated()

    @pytest.mark.parametrize(
        "builder",
        [
            ir.count,
            ir.count_where,
            ir.n_unique,
            ir.minimum,
            ir.maximum,
            ir.mean,
            ir.is_duplicated,
        ],
        ids=lambda builder: builder.__name__,
    )
    def test_reject_what_is_not_an_expression(
        self,
        builder: Callable[[object], ir.Node],
    ) -> None:
        with pytest.raises(TypeError) as excinfo:
            builder("status")

        assert str(excinfo.value) == (
            f"{builder.__name__} expects an IR expression, got 'status' (a str)"
        )

    def test_a_bool_from_python_equality_points_at_eq(self) -> None:
        # == compares nodes as values, so it gives a bool, not a condition.
        with pytest.raises(TypeError) as excinfo:
            ir.count_where(ir.col("status") == "paid")  # type: ignore[arg-type,comparison-overlap]

        assert str(excinfo.value) == (
            "count_where expects an IR expression, got the bool False; "
            "compare with .eq(), not =="
        )

    def test_unsupported_date_formats_and_non_expression_counts_are_rejected(
        self,
    ) -> None:
        assert ir.col("date").is_valid_date(format="%d/%m/%Y").layout.width == 10
        with pytest.raises(ValueError, match="%y is not a date format directive"):
            ir.col("date").is_valid_date(format="%d/%m/%y")
        with pytest.raises(TypeError, match="IR expression"):
            ir.count_true(True)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="IR expression"):
            ir.validate(ir.CountTrue((True,)))  # type: ignore[arg-type]


class TestCol:
    @pytest.mark.parametrize("name", ["a", "Licence No.", "Business Phone Ext.", "_id"])
    def test_column_accepts_any_non_empty_name(self, name: str) -> None:
        assert ir.col(name).name == name

    def test_column_rejects_empty_name(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            ir.col("")


class TestLit:
    @pytest.mark.parametrize(
        ("value", "error", "message"),
        [
            (None, ValueError, "use is_null"),
            (math.nan, ValueError, "cannot be NaN"),
            (decimal.Decimal("NaN"), ValueError, "must be finite"),
            (decimal.Decimal("Infinity"), ValueError, "must be finite"),
            ([1, 2], TypeError, "unsupported literal type list"),
            (object(), TypeError, "unsupported literal type object"),
        ],
    )
    def test_invalid_literals_are_rejected(
        self, value: object, error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            ir.lit(value)  # type: ignore[arg-type]

    def test_literals_of_different_types_are_never_equal(self) -> None:
        literals: list[ir.Lit] = [ir.lit(1), ir.lit(True), ir.lit(1.0), ir.lit("1")]

        for left, right in itertools.combinations(literals, 2):
            assert left != right
        assert ir.lit(1) == ir.lit(1)
        assert hash(ir.lit(1)) == hash(ir.lit(1))
        assert len({ir.lit(1), ir.lit(True)}) == 2

    def test_a_literal_never_equals_a_plain_value(self) -> None:
        assert ir.lit(1) != 1
        assert ir.lit("paid") != "paid"


class TestBetween:
    def test_rejects_reversed_bounds(self) -> None:
        with pytest.raises(
            ValueError, match="between bounds are reversed: 25 is greater than 1"
        ):
            ir.col("Ward").between(25, 1)

    @pytest.mark.parametrize(
        ("low", "high"),
        [(2, 1.5), (decimal.Decimal("2"), 1), (1.5, decimal.Decimal("1.25"))],
        ids=["int-and-float", "decimal-and-int", "float-and-decimal"],
    )
    def test_rejects_reversed_numbers_of_different_kinds(
        self, low: float | decimal.Decimal, high: float | decimal.Decimal
    ) -> None:
        with pytest.raises(ValueError, match="between bounds are reversed"):
            ir.col("Fee").between(low, high)

    @pytest.mark.parametrize(
        ("low", "high"),
        [
            (1, "z"),
            (
                datetime.datetime(2026, 10, 21),
                datetime.datetime(2026, 10, 20, tzinfo=datetime.UTC),
            ),
        ],
        ids=["int-and-str", "naive-and-aware"],
    )
    def test_leaves_bounds_that_do_not_order_to_the_type_rules(
        self, low: ir.LiteralValue, high: ir.LiteralValue
    ) -> None:
        assert ir.col("t").between(low, high) == ir.Between(
            ir.col("t"), ir.Lit(low), ir.Lit(high)
        )


class TestWalk:
    def test_yields_nodes_in_pre_order(self) -> None:
        a, b = ir.col("a"), ir.col("b")
        tree = ir.count_where(a.is_null() | ~b.is_null())

        assert list(ir.walk(tree)) == [
            tree,
            tree.predicate,
            a.is_null(),
            a,
            ~b.is_null(),
            b.is_null(),
            b,
        ]

    def test_finds_children_in_tuple_fields(self) -> None:
        @dataclass(frozen=True, slots=True)
        class AnyOf(ir.Expr):
            operands: tuple[ir.Expr, ...]

        a, b = ir.col("a"), ir.col("b")

        assert list(ir.walk(AnyOf((a, b)))) == [AnyOf((a, b)), a, b]


class TestReferencedColumns:
    def test_lists_each_column_once_in_order_of_appearance(self) -> None:
        a, b = ir.col("a"), ir.col("b")

        columns = ir.referenced_columns(
            ir.count_where(b.is_null() & a.is_null()),
            ir.count(b),
        )

        assert columns == ("b", "a")

    def test_row_count_references_no_columns(self) -> None:
        assert ir.referenced_columns(ir.row_count()) == ()


class TestSliceOf:
    DAY = datetime.date(2025, 5, 8)

    def test_every_row_is_the_empty_slice(self) -> None:
        assert ir.slice_of(None) == {}

    @pytest.mark.parametrize(
        "where",
        [ir.col("day").eq(DAY), ir.lit(DAY).eq(ir.col("day"))],
        ids=["column first", "value first"],
    )
    def test_an_equality_is_its_value_either_way_round(self, where: ir.Expr) -> None:
        assert ir.slice_of(where) == {"day": self.DAY}

    def test_equalities_joined_with_and_are_their_values_by_column_name(
        self,
    ) -> None:
        where = (
            ir.col("region").eq("east")
            & ir.col("day").eq(self.DAY)
            & ir.lit(3).eq(ir.col("batch"))
        )
        found = ir.slice_of(where)
        assert found == {"batch": 3, "day": self.DAY, "region": "east"}
        assert found is not None
        assert list(found) == ["batch", "day", "region"]

    @pytest.mark.parametrize(
        ("value", "kind"),
        [
            (True, bool),
            (3, int),
            (0.5, float),
            (decimal.Decimal("1.10"), decimal.Decimal),
            ("east", str),
            (datetime.datetime(2025, 5, 8, 9, tzinfo=datetime.UTC), datetime.datetime),
            (datetime.time(9), datetime.time),
            (datetime.timedelta(hours=1), datetime.timedelta),
        ],
    )
    def test_values_keep_their_type(self, value: ir.LiteralValue, kind: type) -> None:
        found = ir.slice_of(ir.col("c").eq(value))
        assert found is not None
        assert type(found["c"]) is kind
        assert found["c"] == value

    @pytest.mark.parametrize(
        "where",
        [
            ir.col("day").ge(DAY),
            ir.col("day").ne(DAY),
            ir.col("day").between(DAY, DAY),
            ir.col("day").is_in([DAY]),
            ir.col("day").eq(DAY) | ir.col("region").eq("east"),
            ~ir.col("day").eq(DAY),
            ir.col("day").eq(DAY) & ir.col("day").eq(DAY),
            ir.col("day").eq(DAY) & ir.col("region").is_null(),
            ir.col("day").eq(ir.col("shipped")),
            ir.col("place").field("region").eq("east"),
            ir.col("flag"),
        ],
        ids=[
            "a bound",
            "not equal",
            "a range",
            "a set",
            "or",
            "not",
            "a column twice",
            "an equality and something else",
            "two columns",
            "a nested field",
            "a boolean column",
        ],
    )
    def test_anything_else_is_not_values(self, where: ir.Expr) -> None:
        assert ir.slice_of(where) is None


class TestValidate:
    def test_accepts_trees_made_by_the_builders(self) -> None:
        status = ir.col("status")
        tree = ir.count_where(
            status.is_in(["paid", "shipped"])
            & ir.col("quantity").between(1, 100)
            & ~ir.is_duplicated(ir.col("order_id"), status)
        )

        ir.validate(tree, ir.Agg)

    @pytest.mark.parametrize(
        ("tree", "kind", "message"),
        [
            (
                ir.CountWhere(False),  # type: ignore[arg-type]
                ir.Agg,
                "the predicate of count_where(False) is the bool False, not an IR "
                "expression; compare with .eq(), not ==",
            ),
            (
                ir.count_where(ir.Not(ir.Compare(ir.CompareOp.EQ, ir.col("a"), 1))),  # type: ignore[arg-type]
                ir.Agg,
                "the right of col('a').eq(1) is 1 (an int), not an IR expression",
            ),
            (
                ir.IsDuplicated((ir.col("a"), "b")),  # type: ignore[arg-type]
                ir.Expr,
                "one of the operands of is_duplicated(col('a'), b) is 'b' (a str), "
                "not an IR expression",
            ),
            (
                ir.col("a").is_null(),
                ir.Agg,
                "col('a').is_null() is not an IR aggregation: it has one value "
                "for each row; aggregate it, such as with count_where() for a "
                "condition or mean() for a number",
            ),
            (
                ir.row_count(),
                ir.Expr,
                "row_count() is not an IR expression",
            ),
            (
                ir.Between(ir.col("a"), 1, 5),  # type: ignore[arg-type]
                ir.Expr,
                "the low of col('a').between(1, 5) is 1 (an int), not an IR literal",
            ),
            ("paid", ir.Node, "'paid' (a str) is not an IR node"),
        ],
        ids=[
            "bool-operand",
            "nested-literal",
            "tuple-operand",
            "expr-for-agg",
            "agg-for-expr",
            "bound-for-literal",
            "not-a-node",
        ],
    )
    def test_names_what_is_not_ir_and_where(
        self, tree: object, kind: type[ir.Node], message: str
    ) -> None:
        with pytest.raises(TypeError) as excinfo:
            ir.validate(tree, kind)

        assert str(excinfo.value) == message


class TestField:
    @pytest.mark.parametrize("name", [None, 1, True])
    def test_refuses_nontext_names(self, name: object) -> None:
        with pytest.raises(TypeError, match="field name"):
            ir.col("x").field(name)  # type: ignore[arg-type]

    def test_refuses_empty_names(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            ir.col("x").field("")

    def test_refuses_nonexpression_operands(self) -> None:
        with pytest.raises(TypeError, match="expression"):
            ir.Field(True, "x")  # type: ignore[arg-type]


class TestListLen:
    def test_refuses_nonexpression_operands(self) -> None:
        with pytest.raises(TypeError, match="expression"):
            ir.ListLen(True)  # type: ignore[arg-type]


class TestListGet:
    @pytest.mark.parametrize("index", [True, 1.5, "0", None])
    def test_refuses_noninteger_offsets(self, index: object) -> None:
        with pytest.raises(TypeError, match="integer"):
            ir.col("x").list_get(index)  # type: ignore[arg-type]

    @pytest.mark.parametrize("index", [-(2**63) - 1, 2**63])
    def test_refuses_offsets_outside_portable_range(self, index: int) -> None:
        with pytest.raises(ValueError, match="signed Int64"):
            ir.col("x").list_get(index)

    def test_refuses_nonexpression_operands(self) -> None:
        with pytest.raises(TypeError, match="expression"):
            ir.ListGet(True, 0)  # type: ignore[arg-type]


class TestElement:
    @pytest.mark.parametrize("depth", [-1, True, 1.5])
    def test_rejects_invalid_depths(self, depth: int) -> None:
        with pytest.raises((ValueError, TypeError)):
            ir.Element(depth)

    def test_rejects_unbound_and_escaped_elements(self) -> None:
        with pytest.raises(TypeError, match="outside"):
            ir.validate(ir.Element())
        captured: list[ir.Expr] = []

        def predicate(item: ir.Expr) -> ir.Expr:
            captured.append(item)
            return item.gt(0)

        ir.col("x").list_all(predicate)
        with pytest.raises(TypeError, match="outside"):
            ir.validate(captured[0])


class TestListAll:
    def test_builds_immutable_alpha_equivalent_ir_once(self) -> None:
        calls: list[ir.Expr] = []

        def predicate(item: ir.Expr) -> ir.Expr:
            calls.append(item)
            return item.gt(0)

        expression = ir.col("x").list_all(predicate)
        assert len(calls) == 1
        assert expression == ir.col("x").list_all(lambda other: other.gt(0))
        assert hash(expression) == hash(ir.ListAll(ir.col("x"), ir.Element().gt(0)))
        assert ir.referenced_columns(expression) == ("x",)
        assert ir.referenced_values(expression) == (expression,)
        ir.validate(expression)
        assert eval(str(expression), BUILDERS) == expression

    def test_nested_bindings_round_trip_without_capturing_other_elements(self) -> None:
        expression = ir.col("x").list_all(
            lambda outer: outer.field("values").list_any(
                lambda inner: inner.gt(outer.field("cut")) & inner.gt(ir.col("floor"))
            )
        )
        assert ir.referenced_columns(expression) == ("x", "floor")
        assert eval(str(expression), BUILDERS) == expression
        ir.validate(expression)
        elements = [
            node.depth for node in ir.walk(expression) if isinstance(node, ir.Element)
        ]
        assert elements == [0, 0, 1, 0]

    def test_nested_operand_preserves_outer_scope(self) -> None:
        expression = ir.col("x").list_all(
            lambda outer: outer.field("values").list_any(
                lambda inner: inner.list_get(0).gt(outer.field("cut"))
            )
        )
        rebuilt = ir.rebuild(expression, lambda child: child)
        assert eval(str(rebuilt), BUILDERS) == expression

    def test_rejects_non_expression_predicates(self) -> None:
        with pytest.raises(TypeError, match="compare with"):
            ir.col("x").list_all(lambda _: True)  # type: ignore[arg-type,return-value]
        with pytest.raises(TypeError, match="expects"):
            ir.ListAll(True, ir.lit(True))  # type: ignore[arg-type]


class TestListAny:
    def test_string_round_trips_and_validates(self) -> None:
        expression = ir.col("x").list_any(lambda x: x.is_in(["a", "b"]))
        assert eval(str(expression), BUILDERS) == expression
        ir.validate(expression)

    def test_rejects_non_expression_operands(self) -> None:
        with pytest.raises(TypeError, match="expects"):
            ir.ListAny(ir.col("x"), False)  # type: ignore[arg-type]


class TestFails:
    def test_is_true_where_an_operand_fails_and_reads_as_its_builder(self) -> None:
        node = ir.fails(a.add(1), b.gt(0))

        assert node == ir.Fails((ir.Add(a, ir.lit(1)), b.gt(0)))
        assert str(node) == "fails(col('a').add(1), col('b').gt(0))"

    def test_needs_an_operand_and_refuses_what_is_not_ir(self) -> None:
        with pytest.raises(ValueError, match="at least one"):
            ir.fails()
        with pytest.raises(TypeError, match="fails expects an IR expression"):
            ir.fails(True)  # type: ignore[arg-type]


class TestCanFail:
    @pytest.mark.parametrize(
        ("nodes", "expected"),
        [
            ((a.gt(0),), False),
            ((a.add(b).gt(0),), True),
            ((ir.count_where(a.add(1).gt(0)),), True),
            ((a.gt(0), b.add(1)), True),
            # fails() reads a failure, so it never fails itself.
            ((ir.fails(a.add(1)),), False),
            ((ir.col("x").list_all(lambda x: x.add(1).gt(0)),), True),
            (((a / b).gt(0),), True),
            ((abs(-a).gt(0),), True),
        ],
        ids=[
            "plain",
            "sum",
            "aggregation",
            "any of several",
            "fails",
            "list body",
            "quotient",
            "absolute value",
        ],
    )
    def test_is_true_for_arithmetic_anywhere_but_inside_fails(
        self, nodes: tuple[ir.Node, ...], expected: bool
    ) -> None:
        assert ir.can_fail(*nodes) is expected


class TestCountInvalid:
    def test_reads_as_its_builder(self) -> None:
        assert ir.count_invalid() == ir.CountInvalid()
        assert str(ir.count_invalid()) == "count_invalid()"


class TestMarkers:
    def test_a_column_carries_them_only_when_given(self) -> None:
        markers = ir.Markers(nan=True, values=(-999,))

        assert ir.col("price").missing is None
        assert ir.Col("price", missing=markers).missing == markers
        assert repr(ir.col("price")) == "Col(name='price')"
        assert ir.Col("price", missing=markers) != ir.col("price")

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"nan": 1}, "booleans"),
            ({"values": (object(),)}, "a literal value"),
            ({"values": (float("nan"),)}, "use nan=True"),
        ],
    )
    def test_refuses_what_is_not_a_kind_or_a_literal(
        self, arguments: dict[str, Any], message: str
    ) -> None:
        with pytest.raises(TypeError, match=message):
            ir.Markers(**arguments)

    def test_any_says_whether_anything_besides_no_value_is_missing(self) -> None:
        assert not ir.Markers().any
        assert ir.Markers(empty=True).any


class TestMarked:
    def test_gives_each_column_reference_its_columns_markers(self) -> None:
        price = ir.Markers(nan=True, values=(-999,))
        condition = ir.col("price").gt(0) & ir.col("zone").is_not_null()

        marked = ir.marked(
            condition, lambda name: price if name == "price" else ir.Markers()
        )

        assert (
            marked
            == ir.Col("price", missing=price).gt(0) & ir.col("zone").is_not_null()
        )
        assert condition == ir.col("price").gt(0) & ir.col("zone").is_not_null()

    def test_adds_a_columns_markers_to_a_rules_own(self) -> None:
        numbers = ir.maximum(ir.Col("price", missing=ir.Markers(nan=True)))

        marked = ir.marked(numbers, lambda name: ir.Markers(values=(-999,)))

        assert marked == ir.maximum(
            ir.Col("price", missing=ir.Markers(nan=True, values=(-999,)))
        )


class TestColumnMarkers:
    def test_finds_the_markers_each_column_reference_carries(self) -> None:
        markers = ir.Markers(values=("N/A",))
        node = ir.Col("status", missing=markers).eq("x") | ir.col("price").gt(0)

        assert ir.column_markers(node) == {"status": markers}
