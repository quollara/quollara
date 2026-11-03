from datetime import date, datetime

import pytest

from quollara.core import ir
from quollara.core.words import in_words, written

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
        ],
    )
    def test_simple_conditions_are_written_in_words(
        self, condition: ir.Expr, words: str
    ) -> None:
        assert in_words(condition) == words

    @pytest.mark.parametrize(
        "condition",
        [
            c("sku").str_len().eq(8),
            ~c("status").eq("paid"),
            ir.is_duplicated(c("sku")),
            c("flag"),
            (c("subtotal") + 1).eq(c("total")),
            (c("subtotal") + c("tax")).is_null(),
            ir.lit(0.3).near(c("total"), within=0.005),
            (c("subtotal") + 1).near(c("total"), within=0.005),
            c("total").near(c("subtotal") + 1, within=0.005),
        ],
        ids=[
            "length",
            "not",
            "duplicated",
            "boolean column",
            "comparison of a sum with a value",
            "missing sum",
            "near with the value first",
            "near a sum with a value",
            "near a value with a sum",
        ],
    )
    def test_anything_else_is_written_as_the_builder_code(
        self, condition: ir.Expr
    ) -> None:
        assert in_words(condition) == str(condition)
