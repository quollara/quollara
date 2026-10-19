import dataclasses
import itertools
from collections.abc import Callable
from dataclasses import dataclass

import pytest

from quollara.core import ir


def test_builder_functions_create_nodes() -> None:
    a = ir.col("a")

    assert a == ir.Col("a")
    assert ir.row_count() == ir.RowCount()
    assert ir.count(a) == ir.Count(a)
    assert ir.count_where(a.is_null()) == ir.CountWhere(ir.IsNull(a))


def test_null_tests_build_expected_trees() -> None:
    a = ir.col("a")

    assert a.is_null() == ir.IsNull(a)
    assert a.is_not_null() == ir.Not(ir.IsNull(a))


def test_boolean_operators_build_expected_trees() -> None:
    p, q = ir.col("a").is_null(), ir.col("b").is_null()

    assert (p & q) == ir.And(p, q)
    assert (p | q) == ir.Or(p, q)
    assert ~p == ir.Not(p)


def test_and_binds_tighter_than_or() -> None:
    p, q, r = (ir.col(name).is_null() for name in "abc")

    assert (p & q | r) == ir.Or(ir.And(p, q), r)
    assert (p | q & r) == ir.Or(p, ir.And(q, r))


@pytest.mark.parametrize("operand", [True, 1, "a", None, ir.row_count()])
def test_combining_with_non_expression_raises_type_error(operand: object) -> None:
    p = ir.col("a").is_null()

    with pytest.raises(TypeError):
        _ = p & operand  # type: ignore[operator]
    with pytest.raises(TypeError):
        _ = p | operand  # type: ignore[operator]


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
    misuse: Callable[[ir.Expr, ir.Agg], object],
) -> None:
    with pytest.raises(TypeError, match="no truth value"):
        misuse(ir.col("a").is_null(), ir.row_count())


def test_nodes_are_immutable() -> None:
    a = ir.col("a")

    with pytest.raises(dataclasses.FrozenInstanceError):
        a.name = "b"  # type: ignore[misc]


def test_nodes_compare_and_hash_by_value() -> None:
    def build() -> ir.CountWhere:
        return ir.count_where(ir.col("a").is_null() & ir.col("b").is_not_null())

    first, second = build(), build()

    assert first is not second
    assert first == second
    assert hash(first) == hash(second)
    assert len({first, second}) == 1
    assert first != ir.count_where(ir.col("a").is_null())


def test_nodes_of_different_types_with_equal_fields_are_not_equal() -> None:
    a = ir.col("a")
    nodes: list[ir.Node] = [ir.IsNull(a), ir.Not(a), ir.Count(a), ir.CountWhere(a)]

    for left, right in itertools.combinations(nodes, 2):
        assert left != right


@pytest.mark.parametrize("name", ["a", "Licence No.", "Business Phone Ext.", "_id"])
def test_column_accepts_any_non_empty_name(name: str) -> None:
    assert ir.col(name).name == name


def test_column_rejects_empty_name() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        ir.col("")


def test_walk_yields_nodes_in_pre_order() -> None:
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


def test_walk_finds_children_in_tuple_fields() -> None:
    @dataclass(frozen=True, slots=True)
    class AnyOf(ir.Expr):
        operands: tuple[ir.Expr, ...]

    a, b = ir.col("a"), ir.col("b")

    assert list(ir.walk(AnyOf((a, b)))) == [AnyOf((a, b)), a, b]


def test_referenced_columns_are_unique_in_first_appearance_order() -> None:
    a, b = ir.col("a"), ir.col("b")

    columns = ir.referenced_columns(
        ir.count_where(b.is_null() & a.is_null()),
        ir.count(b),
    )

    assert columns == ("b", "a")


def test_row_count_references_no_columns() -> None:
    assert ir.referenced_columns(ir.row_count()) == ()


a, b, c = ir.col("a"), ir.col("b"), ir.col("c")
BUILDERS = {
    "col": ir.col,
    "row_count": ir.row_count,
    "count": ir.count,
    "count_where": ir.count_where,
}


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
    node: ir.Node, text: str
) -> None:
    assert str(node) == text
    assert eval(text, BUILDERS) == node


def test_repr_keeps_the_dataclass_form() -> None:
    assert repr(a.is_null()) == "IsNull(operand=Col(name='a'))"
