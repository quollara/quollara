from datetime import date, datetime

import pytest

from quollara.core import ir
from quollara.core.words import agreeing, in_words, written

c = ir.col


class TestWritten:
    @pytest.mark.parametrize(
        ("value", "text"),
        [
            ("paid", "'paid'"),
            ("it's", '"it\'s"'),
            (r"^\d{3}$", r"'^\d{3}$'"),
            (date(2026, 1, 1), "2026-01-01"),
            (12.5, "12.5"),
            (True, "True"),
        ],
    )
    def test_values_are_written_as_the_user_wrote_them(
        self, value: object, text: str
    ) -> None:
        assert written(value) == text


class TestInWords:
    @pytest.mark.parametrize(
        ("condition", "words"),
        [
            (c("status").eq("paid"), "status is 'paid'"),
            (c("status").ne("paid"), "status is not 'paid'"),
            (c("quantity").lt(5), "quantity < 5"),
            (c("quantity").le(5), "quantity ≤ 5"),
            (c("quantity").gt(5), "quantity > 5"),
            (
                c("created_at").ge(datetime(2018, 1, 1)),
                "created_at ≥ 2018-01-01 00:00:00",
            ),
            (c("shipped_at").ge(c("created_at")), "shipped_at ≥ created_at"),
            (c("a").eq(c("b")), "a = b"),
            (c("a").ne(c("b")), "a ≠ b"),
            (c("status").is_in(["paid", "new"]), "status is one of 'paid', 'new'"),
            (c("quantity").between(1, 100), "quantity is between 1 and 100"),
            (c("sku").matches("^[A-Z]{3}$"), "sku matches '^[A-Z]{3}$'"),
            (c("amount").is_null(), "amount is missing"),
            (
                c("amount").is_null(nan_is_missing=True),
                "amount is missing (including NaN)",
            ),
            (
                c("amount").is_not_null(nan_is_missing=True),
                "amount is present (excluding NaN)",
            ),
            (c("amount").is_not_null(), "amount is present"),
            ((c("subtotal") + c("tax")).eq(c("total")), "subtotal + tax = total"),
            (c("total").ne(c("subtotal") + c("tax")), "total ≠ subtotal + tax"),
            ((c("subtotal") + c("tax")).eq(10), "subtotal + tax is 10"),
            ((c("subtotal") + c("tax")).gt(0), "subtotal + tax > 0"),
            (
                (c("subtotal") + c("tax")).between(1, 100),
                "subtotal + tax is between 1 and 100",
            ),
            ((c("a") + c("b")).is_in([1, 2]), "a + b is one of 1, 2"),
            (c("total").near(0.3, within=0.005), "total is within 0.005 of 0.3"),
            (
                (c("item_kg") + c("box_kg")).near(c("shipped_kg")),
                "item_kg + box_kg = shipped_kg, up to float rounding",
            ),
            (c("total").near(c("paid"), within=0), "total is within 0 of paid"),
            (
                (c("subtotal") + c("tax")).near(c("total"), within=0.005),
                "subtotal + tax is within 0.005 of total",
            ),
            (
                c("total").near(c("subtotal") + c("tax") + c("fee"), within=1e-09),
                "total is within 1e-09 of subtotal + tax + fee",
            ),
            ((c("subtotal") + 1).eq(c("total")), "subtotal + 1 = total"),
            (
                ir.lit(0.3).near(c("total"), within=0.005),
                "0.3 is within 0.005 of total",
            ),
            (
                c("total").near(c("subtotal") + 1, within=0.005),
                "total is within 0.005 of subtotal + 1",
            ),
            (
                (c("quantity") * c("price")).near(c("market_value"), within=0.005),
                "quantity × price is within 0.005 of market_value",
            ),
            (abs(c("end") - c("start")).le(5), "|end − start| ≤ 5"),
            ((c("filled") / c("ordered")).ge(0.9), "filled ÷ ordered ≥ 0.9"),
            ((-c("delta")).lt(0), "−delta < 0"),
            ((c("a") - (c("b") - c("c"))).gt(0), "a − (b − c) > 0"),
            ((c("a") - c("b") - c("c")).gt(0), "a − b − c > 0"),
            (((c("a") + c("b")) * c("c")).ge(1), "(a + b) × c ≥ 1"),
            ((c("a") / (c("b") * c("c"))).eq(c("d")), "a ÷ (b × c) = d"),
            ((c("a") * c("b") / c("c")).eq(c("d")), "a × b ÷ c = d"),
            ((-(c("a") + c("b"))).gt(0), "−(a + b) > 0"),
            ((c("price") * 100).le(5), "price × 100 ≤ 5"),
            (ir.lit(5).eq(c("quantity")), "quantity is 5"),
            (ir.lit(5).lt(c("quantity")), "quantity > 5"),
            (ir.lit(5).ge(c("quantity")), "quantity ≤ 5"),
            (ir.lit("paid").ne(c("status")), "status is not 'paid'"),
            (
                c("status").eq("paid") & c("amount").gt(0),
                "status is 'paid' and amount > 0",
            ),
            (
                c("status").eq("paid") & (c("amount").gt(0) | c("note").is_null()),
                "status is 'paid' and (amount > 0 or note is missing)",
            ),
            (
                (c("status").eq("paid") & c("amount").gt(0)) | c("note").is_null(),
                "(status is 'paid' and amount > 0) or note is missing",
            ),
            (c("ok"), "ok is true"),
            (c("customer").field("email").is_not_null(), "customer.email is present"),
            (c("items").list_get(0).field("sku").eq("A"), "items[0].sku is 'A'"),
            (c("items").list_get(-1).is_null(), "items[-1] is missing"),
            (c("a").field("b").matches("^x"), "a.b matches '^x'"),
            (c("a").field("on").is_valid_date(), "a.on is a date written YYYY-MM-DD"),
            (c("sku").str_len().eq(8), "length of sku is 8"),
            (c("items").list_len().ge(1), "number of items in items ≥ 1"),
        ],
    )
    def test_simple_conditions_are_written_in_words(
        self, condition: ir.Expr, words: str
    ) -> None:
        assert in_words(condition) == words

    @pytest.mark.parametrize(
        ("condition", "words"),
        [
            (~c("status").eq("paid"), "status is not 'paid'"),
            (~c("status").ne("paid"), "status is 'paid'"),
            (~c("quantity").lt(5), "not (quantity < 5)"),
            (
                ~c("status").is_in(["void", "test"]),
                "status is not one of 'void', 'test'",
            ),
            (~c("quantity").between(1, 100), "quantity is not between 1 and 100"),
            (~c("sku").matches("^X"), "sku does not match '^X'"),
            (
                ~c("issued").is_valid_date(format="%d/%m/%Y"),
                "issued is not a date written DD/MM/YYYY",
            ),
            (~c("ok"), "ok is false"),
            (
                ~(c("lat").eq(0) & c("lon").eq(0)),
                "not (lat is 0 and lon is 0)",
            ),
            (~~c("a").is_null(), "not (a is present)"),
        ],
    )
    def test_negations_are_written_in_words(
        self, condition: ir.Expr, words: str
    ) -> None:
        assert in_words(condition) == words

    @pytest.mark.parametrize(
        ("condition", "words"),
        [
            (
                c("lat").is_null().eq(c("lon").is_null()),
                "lat is missing exactly when lon is missing",
            ),
            (
                c("start").is_null().ne(c("end").is_null()),
                "either start is missing or end is missing, not both",
            ),
            (
                ~c("start").is_null().eq(c("end").is_null()),
                "either start is missing or end is missing, not both",
            ),
            (
                (c("a").gt(0) & c("b").gt(0)).eq(c("c").is_null()),
                "(a > 0 and b > 0) exactly when c is missing",
            ),
            (
                c("a").is_null().eq(c("b").is_null()) & c("c").gt(0),
                "(a is missing exactly when b is missing) and c > 0",
            ),
        ],
    )
    def test_two_conditions_compared_are_written_in_words(
        self, condition: ir.Expr, words: str
    ) -> None:
        assert in_words(condition) == words

    @pytest.mark.parametrize(
        ("condition", "words"),
        [
            (
                ir.count_true(c("a").eq("3"), c("b").eq("3")).eq(1),
                "exactly 1 of (a is '3'; b is '3') is true",
            ),
            (
                ir.count_true(c("a").gt(0), c("b").gt(0), c("c").gt(0)).eq(2),
                "exactly 2 of (a > 0; b > 0; c > 0) are true",
            ),
            (
                ir.count_true(c("a").is_not_null(), c("b").is_not_null()).eq(0),
                "none of (a is present; b is present) is true",
            ),
            (
                ir.count_true(c("a").is_not_null(), c("b").is_not_null()).eq(2),
                "all of (a is present; b is present) are true",
            ),
            (
                ir.count_true(c("a").gt(0), c("b").gt(0)).ne(1),
                "not exactly 1 of (a > 0; b > 0) is true",
            ),
            (
                ir.count_true(c("a").gt(0), c("b").gt(0)).ge(1),
                "at least 1 of (a > 0; b > 0) is true",
            ),
            (
                ir.count_true(c("a").gt(0), c("b").gt(0)).le(1),
                "at most 1 of (a > 0; b > 0) is true",
            ),
            (
                ir.count_true(c("a").gt(0), c("b").gt(0), c("c").gt(0)).gt(1),
                "more than 1 of (a > 0; b > 0; c > 0) is true",
            ),
            (
                ir.count_true(c("a").gt(0), c("b").gt(0), c("c").gt(0)).lt(2),
                "fewer than 2 of (a > 0; b > 0; c > 0) are true",
            ),
            (
                ir.lit(1).le(ir.count_true(c("a").gt(0), c("b").gt(0))),
                "at least 1 of (a > 0; b > 0) is true",
            ),
            (
                ir.count_true(c("a").is_not_null(), c("b").is_not_null()).is_in([0, 2]),
                "0 or 2 of (a is present; b is present) are true",
            ),
            (
                ir.count_true(c("a").gt(0), c("b").gt(0), c("c").gt(0)).is_in(
                    [0, 1, 3]
                ),
                "0, 1 or 3 of (a > 0; b > 0; c > 0) are true",
            ),
            (
                ir.count_true(c("a").gt(0), c("b").gt(0), c("c").gt(0)).between(1, 2),
                "between 1 and 2 of (a > 0; b > 0; c > 0) are true",
            ),
            (
                ir.count_true(c("a").is_in(["x", "y"]), c("b").gt(0) | c("c").gt(0)).eq(
                    1
                ),
                "exactly 1 of (a is one of 'x', 'y'; b > 0 or c > 0) is true",
            ),
        ],
    )
    def test_counts_of_true_conditions_are_written_in_words(
        self, condition: ir.Expr, words: str
    ) -> None:
        assert in_words(condition) == words

    @pytest.mark.parametrize(
        ("condition", "words"),
        [
            (
                c("items").list_all(lambda item: item.field("quantity").between(1, 9)),
                "item.quantity is between 1 and 9 for every item in items",
            ),
            (
                c("params").list_any(lambda item: item.field("key").eq("id")),
                "item.key is 'id' for at least one item in params",
            ),
            (
                c("tags").list_all(lambda tag: tag.str_len().gt(0)),
                "length of item > 0 for every item in tags",
            ),
            (
                c("flags").list_any(lambda flag: flag),
                "item is true for at least one item in flags",
            ),
            (
                c("items").list_all(
                    lambda item: item.field("q").is_not_null() & item.field("q").gt(0)
                ),
                "(item.q is present and item.q > 0) for every item in items",
            ),
            (
                c("groups").list_all(
                    lambda group: group.field("values").list_any(
                        lambda value: value.gt(group.field("minimum"))
                    )
                ),
                "(item2 > item.minimum for at least one item2 in item.values) "
                "for every item in groups",
            ),
            (
                c("status").eq("paid")
                & c("items").list_all(lambda item: item.field("q").gt(0)),
                "status is 'paid' and (item.q > 0 for every item in items)",
            ),
            (
                ~c("items").list_all(lambda item: item.gt(0)),
                "not (item > 0 for every item in items)",
            ),
            (
                c("items").list_all(lambda item: item.gt(c("minimum"))),
                "item > minimum for every item in items",
            ),
        ],
    )
    def test_conditions_on_list_items_are_written_in_words(
        self, condition: ir.Expr, words: str
    ) -> None:
        assert in_words(condition) == words

    @pytest.mark.parametrize(
        "condition",
        [
            ir.is_duplicated(c("sku")),
            ~ir.is_duplicated(c("sku")),
            (c("subtotal") + c("tax")).is_null(),
            ir.count_true().eq(0),
            ir.count_true(c("a").gt(0)).eq(c("n")),
            ir.count_true(c("a").gt(0), ir.is_duplicated(c("b"))).eq(1),
            ir.count_true(c("a").gt(0)).eq(1.5),
            ir.count_true(c("a").gt(0)).is_in([0.5]),
            c("a").is_null().eq(ir.is_duplicated(c("b"))),
            c("a").is_null().ne(ir.is_duplicated(c("b"))),
            c("a").is_null().lt(c("b").is_null()),
            c("items").list_all(lambda item: ir.is_duplicated(item)),
            c("items").list_all(lambda item: item.gt(0) & ir.is_duplicated(item)),
            c("groups").list_all(
                lambda group: group.list_any(
                    lambda value: value.str_len().eq(1) | ir.is_duplicated(group)
                )
            ),
        ],
        ids=[
            "duplicated",
            "not duplicated",
            "missing sum",
            "count of no conditions",
            "count compared with a column",
            "count of a condition without words",
            "count compared with a fraction",
            "count one of fractions",
            "condition exactly when one without words",
            "condition or one without words, not both",
            "conditions ordered",
            "list items under a condition without words",
            "list items under a part without words",
            "nested list items under a condition without words",
        ],
    )
    def test_anything_else_is_written_as_the_builder_code(
        self, condition: ir.Expr
    ) -> None:
        assert in_words(condition) == str(condition)

    def test_a_part_without_words_is_its_builder_code(self) -> None:
        condition = c("status").eq("paid") & ir.is_duplicated(c("sku"))

        assert in_words(condition) == "status is 'paid' and is_duplicated(col('sku'))"


class TestAgreeing:
    @pytest.mark.parametrize(
        ("phrase", "one"),
        [
            ("are outside [0, 10]", "is outside [0, 10]"),
            ("have a duplicate", "has a duplicate"),
            ("do not match", "does not match"),
            ("match 'A.*'", "matches 'A.*'"),
            ("are", "is"),
        ],
    )
    def test_one_takes_the_singular(self, phrase: str, one: str) -> None:
        assert agreeing(1, phrase) == one

    @pytest.mark.parametrize("count", [0, 2, 1000])
    def test_any_other_count_keeps_the_plural(self, count: int) -> None:
        assert agreeing(count, "are outside [0, 10]") == "are outside [0, 10]"
