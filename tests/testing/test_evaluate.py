import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar

import pyarrow as pa
import pytest
from support.rules import MeanAtLeast

import quollara as qa
from quollara.core import ir
from quollara.core.errors import IRTypeError
from quollara.core.rule import Outcome, Rule
from quollara.runtimes.polars import PolarsRuntime

c = ir.col


PAID = c("status").eq("paid")


ORDERS: list[dict[str, Any]] = [
    {"id": 1, "status": "paid", "amount": 25.0, "refund": 0.0, "sku": "A"},
    {"id": 2, "status": "paid", "amount": None, "refund": 5.0, "sku": "B"},
    {"id": 3, "status": "paid", "amount": 0.0, "refund": 1.0, "sku": "A"},
    {"id": 4, "status": "new", "amount": None, "refund": None, "sku": "A"},
    {"id": 5, "status": "new", "amount": 12.0, "refund": 20.0, "sku": None},
    {"id": 6, "status": None, "amount": None, "refund": 0.0, "sku": "B"},
    {"id": 7, "status": "cancelled", "amount": 9.0, "refund": 9.0, "sku": "C"},
    {"id": 8, "status": "paid", "amount": 40.0, "refund": None, "sku": "B"},
]


RULES = [
    qa.rules.NotNull("amount"),
    qa.rules.NotNull("amount", mostly=0.5),
    qa.rules.Between("amount", low=0.01),
    qa.rules.Between("amount", 1, 30),
    qa.rules.InSet("sku", ["A", "B"]),
    qa.rules.Matches("sku", "^[AB]$"),
    qa.rules.Unique("sku"),
    qa.rules.Unique(["sku", "status"]),
    qa.rules.Satisfies(c("amount").gt(10)),
    qa.rules.Satisfies(c("refund").le(c("amount")), mostly=0.5),
]


@dataclass(frozen=True)
class AmountsAboveZero(Rule):
    """A custom rule that does not report the rows it skips."""

    rule_type: ClassVar[str] = "amounts_above_zero"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"bad": ir.count_where(self.failing_rows())}

    def failing_rows(self) -> ir.Expr:
        return c("amount").le(0)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.passed_if(values["bad"] == 0, failing=values["bad"])

    def describe(self) -> str:
        return "amount is above zero"


EXAMPLE: list[dict[str, Any]] = [
    {"status": "paid", "amount": 0.0},
    {"status": "paid", "amount": None},
    {"status": None, "amount": None},
    {"status": "paid", "amount": 40.0},
]


@dataclass(frozen=True)
class ComparedWithEquals(Rule):
    """A custom rule written with Python's == by mistake."""

    rule_type: ClassVar[str] = "compared_with_equals"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def failing_rows(self) -> ir.Expr:
        return c("sku") == "A"  # type: ignore[return-value,comparison-overlap]

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return Outcome.passed_if(True)

    def describe(self) -> str:
        return "sku is A"


@dataclass(frozen=True)
class PerRowAverage(Rule):
    """A custom rule whose decision breaks on a single row."""

    rule_type: ClassVar[str] = "per_row_average"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count(), "bad": ir.count_where(c("amount").le(0))}

    def failing_rows(self) -> ir.Expr:
        return c("amount").le(0)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        spread = values["bad"] / (values["rows"] - 1)
        return Outcome.passed_if(spread == 0, failing=values["bad"], skipped=0)

    def describe(self) -> str:
        return "amount is above zero"


@dataclass(frozen=True)
class DecidesWithABool(Rule):
    """A custom rule whose evaluate returns a bool, not an Outcome."""

    rule_type: ClassVar[str] = "decides_with_a_bool"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"rows": ir.row_count()}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        return values["rows"] > 0  # type: ignore[no-any-return]

    def describe(self) -> str:
        return "has rows"


class TestEvaluate:
    def test_scoped_currency_check_reads_the_same_before_and_after_a_run(self) -> None:
        rows: list[dict[str, str | None]] = [
            {"status": "active", "currency": "USD"},
            {"status": "active", "currency": "CAD"},
            {"status": "active", "currency": None},
            {"status": "closed", "currency": None},
        ]
        rule = qa.rules.InSet(
            "currency",
            ["USD", "EUR"],
            where=c("status").eq("active"),
            description="Check the trading currency",
        )
        expected = (
            "For rows where status is 'active', currency is one of 'USD', 'EUR'. "
            "Rows missing currency are skipped."
        )
        preview = qa.testing.evaluate(rule, rows)
        dataset = qa.sources.InMemory(pa.Table.from_pylist(rows), name="positions")
        run = qa.run(
            qa.Suite("positions", dataset=dataset, checks=[rule]),
            runtime=PolarsRuntime(),
        )
        record = run.to_dict()["checks"][0]

        assert rule.describe() == expected
        assert str(preview).splitlines()[0] == expected
        assert record["statement"] == expected
        assert record["description"] == "Check the trading currency"
        assert preview.verdicts == (
            "passes",
            "fails",
            "skipped: currency is missing",
            "out of scope",
        )
        assert (
            record["applies_to"],
            record["passing"],
            record["failing"],
            record["skipped"],
        ) == (3, 1, 1, 1)

    @pytest.mark.parametrize("where", [None, PAID], ids=["all rows", "where"])
    @pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.check_id)
    def test_agrees_with_a_run_on_the_same_rows(
        self, rule: Rule, where: ir.Expr | None
    ) -> None:
        rule = dataclasses.replace(rule, where=where)
        failures = qa.FailingRows()
        dataset = qa.sources.InMemory(pa.Table.from_pylist(ORDERS), name="orders")
        suite = qa.Suite("orders", dataset=dataset, checks=[rule])
        check = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures).checks[0]

        tried = qa.testing.evaluate(rule, ORDERS)

        outcome = tried.outcome
        assert (check.status is qa.Status.PASSED) == tried.passed
        assert (
            outcome.observed,
            outcome.required,
            outcome.failing,
            outcome.skipped,
            outcome.missing_columns,
            outcome.message,
        ) == (
            check.observed,
            check.required,
            check.failing,
            check.skipped,
            check.missing_columns,
            check.message,
        )
        if rule.failing_rows() is not None:
            captured = failures.for_check(rule).column("id").to_pylist()
            assert [ORDERS[i]["id"] for i in tried.failing] == captured

    @pytest.mark.parametrize(
        ("rule", "rows", "verdicts"),
        [
            (
                qa.rules.NotNull("amount", where=PAID),
                [("paid", None), ("paid", 1.0), ("new", None)],
                ["fails", "passes", "out of scope"],
            ),
            (
                qa.rules.Between("amount", 1, 10, where=PAID),
                [("paid", 0.0), ("paid", None), ("new", 0.0), ("paid", 5.0)],
                ["fails", "skipped: amount is missing", "out of scope", "passes"],
            ),
            (
                qa.rules.InSet("amount", [1.0, 2.0], where=PAID),
                [("paid", 3.0), ("paid", None), (None, 3.0), ("paid", 2.0)],
                ["fails", "skipped: amount is missing", "out of scope", "passes"],
            ),
            (
                qa.rules.Satisfies(c("amount").gt(0), where=PAID),
                [("paid", 0.0), ("paid", None), ("new", 0.0), ("paid", 40.0)],
                ["fails", "skipped: amount is missing", "out of scope", "passes"],
            ),
            (
                # A duplicate out of scope does not count.
                qa.rules.Unique("amount", where=PAID),
                [
                    ("paid", 1.0),
                    ("paid", 1.0),
                    ("paid", None),
                    ("new", 2.0),
                    ("paid", 2.0),
                ],
                [
                    "fails",
                    "fails",
                    "skipped: amount is missing",
                    "out of scope",
                    "passes",
                ],
            ),
        ],
        ids=lambda value: value.rule_type if isinstance(value, Rule) else "",
    )
    def test_each_row_gets_a_verdict(
        self,
        rule: Rule,
        rows: list[tuple[str | None, float | None]],
        verdicts: list[str],
    ) -> None:
        examples = [{"status": status, "amount": amount} for status, amount in rows]

        tried = qa.testing.evaluate(rule, examples)

        assert list(tried.verdicts) == verdicts
        assert tried.failing == tuple(i for i, v in enumerate(verdicts) if v == "fails")
        assert tried.skipped == tuple(
            i for i, v in enumerate(verdicts) if v.startswith("skipped")
        )

    def test_a_row_an_expression_fails_on_is_invalid_and_counts_against_it(
        self,
    ) -> None:
        tried = qa.testing.evaluate(
            qa.rules.Satisfies(c("a").add(c("b")).gt(0), mostly=0.5),
            [{"a": 2**63 - 1, "b": 1}, {"a": 1, "b": 1}, {"a": None, "b": 1}],
        )

        assert tried.verdicts == (
            "invalid: add result does not fit signed Int64",
            "passes",
            "skipped: a is missing",
        )
        assert tried.invalid == (0,)
        # One of the two rows judged passed: the invalid one did not.
        assert tried.outcome.observed == 0.5

    def test_a_row_its_where_fails_on_is_invalid_not_out_of_scope(self) -> None:
        tried = qa.testing.evaluate(
            qa.rules.NotNull("b", where=c("a").add(1).gt(0)),
            [{"a": 2**63 - 1, "b": 1}, {"a": -5, "b": 1}, {"a": 1, "b": None}],
        )

        assert tried.verdicts == (
            "invalid: add result does not fit signed Int64",
            "out of scope",
            "fails",
        )

    def test_a_pattern_check_skips_a_missing_value(self) -> None:
        tried = qa.testing.evaluate(
            qa.rules.Matches("sku", "^[A-Z]$"),
            [{"sku": "a"}, {"sku": None}, {"sku": "A"}],
        )

        assert tried.verdicts == ("fails", "skipped: sku is missing", "passes")

    def test_a_skipped_row_names_every_column_it_is_missing(self) -> None:
        rule = qa.rules.Satisfies(c("refund").le(c("amount")))
        rows: list[dict[str, Any]] = [
            {"amount": None, "refund": None},
            {"amount": 5.0, "refund": None},
        ]

        tried = qa.testing.evaluate(rule, rows)

        # In the order the condition names them.
        assert tried.verdicts == (
            "skipped: refund or amount is missing",
            "skipped: refund is missing",
        )

    def test_a_rule_on_the_whole_dataset_has_no_verdicts(self) -> None:
        tried = qa.testing.evaluate(
            MeanAtLeast("amount", minimum=20, where=PAID),
            [{"status": "paid", "amount": 10.0}, {"status": "new", "amount": 30.0}],
        )

        assert (tried.verdicts, tried.failing, tried.skipped) == ((), (), ())
        assert not tried.passed
        assert tried.outcome.message == "mean is 10.0"

    def test_a_custom_rule_that_counts_failing_rows_must_count_skipped_ones(
        self,
    ) -> None:
        # Its missing amounts would otherwise be counted as passing.
        with pytest.raises(ValueError, match="failing and skipped are given together"):
            qa.testing.evaluate(
                AmountsAboveZero(), [{"amount": -1.0}, {"amount": None}]
            )

    def test_it_prints_as_a_table_of_rows_and_verdicts(self) -> None:
        tried = qa.testing.evaluate(
            qa.rules.Satisfies(c("amount").gt(0), where=PAID), EXAMPLE
        )

        assert str(tried) == (
            "For rows where status is 'paid', amount > 0. "
            "Rows are skipped if a missing value leaves the condition undecided.\n"
            "\n"
            "row  status  amount  verdict\n"
            "0    'paid'  0.0     fails\n"
            "1    'paid'  —       skipped: amount is missing\n"
            "2    —       —       out of scope\n"
            "3    'paid'  40.0    passes\n"
            "\n"
            "The check fails on these rows: 1 of 2 rows does not satisfy it"
        )
        assert repr(tried) == str(tried)

    def test_text_with_line_breaks_stays_on_its_row(self) -> None:
        tried = qa.testing.evaluate(
            qa.rules.NotNull("note"),
            [{"note": "line one\nline two"}, {"note": "tab\there"}, {"note": "a\\b"}],
        )

        assert str(tried).splitlines()[2:6] == [
            "row  note                  verdict",
            "0    'line one\\nline two'  passes",
            "1    'tab\\there'           passes",
            "2    'a\\\\b'                passes",
        ]

    def test_a_rule_on_the_whole_dataset_prints_its_rows_without_verdicts(self) -> None:
        tried = qa.testing.evaluate(MeanAtLeast("amount"), [{"amount": 25.0}])

        assert str(tried) == (
            "mean of amount is at least 0\n"
            "\n"
            "row  amount\n"
            "0    25.0\n"
            "\n"
            "The check passes on these rows: mean is 25.0"
        )

    def test_a_notebook_shows_the_same_table_escaped(self) -> None:
        rule = qa.rules.InSet("sku", ["<A>"])
        tried = qa.testing.evaluate(rule, [{"sku": "<B>"}, {"sku": None}])

        shown = tried._repr_html_()

        assert "<th>row</th><th>sku</th><th>verdict</th>" in shown
        assert "<td>0</td><td>&#x27;&lt;B&gt;&#x27;</td><td>fails</td>" in shown
        assert "<td>1</td><td>—</td><td>skipped: sku is missing</td>" in shown
        assert (
            "<strong>sku is one of &#x27;&lt;A&gt;&#x27;. "
            "Rows missing sku are skipped.</strong>" in shown
        )
        assert (
            "<p>The check fails on these rows: 1 of 1 values is not in the set</p>"
            in (shown)
        )

    def test_rows_can_be_a_pyarrow_table(self) -> None:
        table = pa.table({"amount": pa.array([None, 2], pa.int32())})

        tried = qa.testing.evaluate(qa.rules.Between("amount", 1, 3), table)

        assert tried.verdicts == ("skipped: amount is missing", "passes")

    def test_a_column_of_only_missing_values_has_no_type_and_still_checks(self) -> None:
        rows = [{"amount": None}, {"amount": None}]

        assert qa.testing.evaluate(qa.rules.NotNull("amount"), rows).failing == (0, 1)
        assert qa.testing.evaluate(qa.rules.Between("amount", 1, 3), rows).passed

    def test_schema_declares_the_types_of_some_columns(self) -> None:
        rows: list[dict[str, Any]] = [
            {"created": None, "amount": 3},
            {"created": date(2025, 5, 1), "amount": 4},
        ]
        rule = qa.rules.Satisfies(
            c("amount").gt(3.5) & c("created").ge(date(2026, 1, 1))
        )

        tried = qa.testing.evaluate(rule, rows, schema={"amount": pa.float64()})

        assert [row["amount"] for row in tried.rows] == [3.0, 4.0]
        assert tried.verdicts == ("fails", "fails")
        without = qa.testing.evaluate(
            qa.rules.Between("created", low=date(2026, 1, 1)),
            [{"created": None}],
            schema={"created": pa.date32()},
        )
        assert without.verdicts == ("skipped: created is missing",)

    @pytest.mark.parametrize("schema", [None, {"quantity": pa.int64()}])
    def test_a_column_a_row_leaves_out_is_missing_in_that_row(
        self, schema: Mapping[str, pa.DataType] | None
    ) -> None:
        rows: list[dict[str, Any]] = [{"id": 1}, {"id": 2, "quantity": 4}]

        tried = qa.testing.evaluate(qa.rules.NotNull("quantity"), rows, schema=schema)

        assert tried.columns == ("id", "quantity")
        assert tried.rows == ({"id": 1, "quantity": None}, {"id": 2, "quantity": 4})
        assert tried.verdicts == ("fails", "passes")

    @pytest.mark.parametrize(
        ("values", "declared", "seen"),
        [
            (
                [datetime(2025, 5, 1), date(2025, 5, 2)],
                pa.date32(),
                [date(2025, 5, 1), date(2025, 5, 2)],
            ),
            ([2**64, 0], pa.decimal128(30, 0), [Decimal(2**64), Decimal(0)]),
        ],
        ids=["dates and timestamps", "beyond int64"],
    )
    def test_a_declared_type_holds_values_no_guessed_type_would(
        self, values: list[Any], declared: pa.DataType, seen: list[Any]
    ) -> None:
        rows = [{"value": value} for value in values]

        tried = qa.testing.evaluate(
            qa.rules.NotNull("value"), rows, schema={"value": declared}
        )

        assert [row["value"] for row in tried.rows] == seen
        assert tried.verdicts == ("passes", "passes")

    def test_rows_without_columns_still_count(self) -> None:
        tried = qa.testing.evaluate(
            qa.rules.Satisfies(ir.lit(False), name="never"), [{}, {}]
        )

        assert tried.columns == ()
        assert tried.failing == (0, 1)

    @pytest.mark.parametrize(
        ("rows", "schema", "error", "message"),
        [
            ({"amount": [1, 2]}, None, TypeError, "rows must be a list of dicts"),
            ([1, 2], None, TypeError, r"rows\[0\] is a int, not a dict"),
            ([{"amount": 1}], {"amount": "int"}, TypeError, "not a pyarrow type"),
            (
                [{"amount": 1}],
                {"amonut": pa.int64()},
                ValueError,
                "'amonut', which no row",
            ),
            (
                pa.table({"amount": [1]}),
                {"amount": pa.int64()},
                TypeError,
                "a pyarrow Table has its own types",
            ),
            (
                [{"amount": "x"}],
                {"amount": pa.int64()},
                ValueError,
                "the values of 'amount' don't fit int64",
            ),
            (
                [{"amount": 1}, {"amount": "x"}],
                None,
                ValueError,
                "the values of 'amount' don't fit one type .*; declare it with schema=",
            ),
            (
                [{"amount": 2**64}],
                None,
                ValueError,
                "the values of 'amount' don't fit one type .*; declare it with schema=",
            ),
        ],
        ids=[
            "columns",
            "not-dicts",
            "not-a-type",
            "unknown-column",
            "schema-with-table",
            "value-of-wrong-type",
            "mixed-values",
            "too-large-for-any-type",
        ],
    )
    def test_rows_that_cannot_be_typed_are_refused(
        self, rows: Any, schema: Any, error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            qa.testing.evaluate(qa.rules.NotNull("amount"), rows, schema=schema)

    @pytest.mark.parametrize(
        "rule",
        [
            qa.rules.Between("amount", low=0.01),
            qa.rules.NotNull("amonut"),
            qa.rules.NotNull("amount", where=c("amount")),
            qa.rules.NotNull("amount", where=c("state").eq("paid")),
        ],
        ids=[
            "ill-typed",
            "unknown-column",
            "where-not-boolean",
            "where-unknown-column",
        ],
    )
    def test_a_rule_that_cannot_run_raises_the_error_a_run_reports(
        self, rule: Rule
    ) -> None:
        rows = [{"amount": "12.50", "status": "paid"}]
        dataset = qa.sources.InMemory(pa.Table.from_pylist(rows))
        check = qa.run(
            qa.Suite("s", dataset=dataset, checks=[rule]), runtime=PolarsRuntime()
        ).checks[0]
        assert check.error is not None

        with pytest.raises(IRTypeError) as excinfo:
            qa.testing.evaluate(rule, rows)

        # The run's error gives the same reason, of the same type.
        reason = f"Could not compute the check: {excinfo.value}. "
        assert check.error.message.startswith(reason)
        assert excinfo.value.error_type is check.error.type

    @pytest.mark.parametrize(
        ("rule", "message"),
        [
            (
                qa.rules.Satisfies(c("amount").add(1).gt(0)),
                "add expects a number, but col('amount') is string",
            ),
            (
                qa.rules.NotNull("amount", where=c("amount").add(1).gt(0)),
                "where=: add expects a number, but col('amount') is string",
            ),
        ],
        ids=["own", "where"],
    )
    def test_an_expression_that_can_fail_names_where_only_for_where(
        self, rule: Rule, message: str
    ) -> None:
        with pytest.raises(IRTypeError) as excinfo:
            qa.testing.evaluate(rule, [{"amount": "12.50"}])

        assert str(excinfo.value) == message

    def test_a_rule_that_hands_no_ir_is_refused(self) -> None:
        with pytest.raises(
            TypeError, match=r"failing_rows\(\): .*compare with \.eq\(\)"
        ):
            qa.testing.evaluate(ComparedWithEquals(), [{"sku": "A"}])

    def test_a_rule_that_decides_without_an_outcome_is_refused(self) -> None:
        with pytest.raises(
            TypeError, match=r"^evaluate returned bool, not an Outcome$"
        ):
            qa.testing.evaluate(DecidesWithABool(), [{"sku": "A"}])

    def test_an_error_in_the_rule_on_one_row_says_which_row(self) -> None:
        with pytest.raises(ZeroDivisionError) as excinfo:
            qa.testing.evaluate(PerRowAverage(), [{"amount": -1.0}, {"amount": 2.0}])

        assert excinfo.value.__notes__ == [
            "while deciding whether row 1 is skipped, by evaluating the rule on that "
            "row alone"
        ]

    @pytest.mark.parametrize(
        ("rule", "table", "verdicts"),
        [
            (
                qa.rules.Between("x", 0.01, 100),
                pa.table({"x": [Decimal("0.00"), Decimal("0.01"), None]}),
                ("fails", "passes", "skipped: x is missing"),
            ),
            (
                qa.rules.InSet("x", [0.01, 1]),
                pa.table({"x": [Decimal("0.01"), Decimal("1"), Decimal("2")]}),
                ("passes", "passes", "fails"),
            ),
            (
                qa.rules.Satisfies(ir.lit(0.01).eq(ir.col("x"))),
                pa.table({"x": [Decimal("0.01"), Decimal("0.02")]}),
                ("passes", "fails"),
            ),
            (
                qa.rules.NotNull("x", where=ir.col("price").ge(0.01)),
                pa.table({"price": [Decimal("0.01"), Decimal("0")], "x": [None, 1]}),
                ("fails", "out of scope"),
            ),
            (
                qa.rules.Satisfies(ir.col("x").eq(2**53)),
                pa.table({"x": [float(2**53), float(2**53 + 2)]}),
                ("passes", "fails"),
            ),
            (
                qa.rules.Satisfies(ir.col("x").eq(0.1)),
                pa.table({"x": pa.array([0.1, None], pa.float32())}),
                ("fails", "skipped: x is missing"),
            ),
            (
                qa.rules.Satisfies(ir.col("x").eq(ir.col("y"))),
                pa.table({"x": [2**53 + 1], "y": [2**53]}),
                ("fails",),
            ),
            (
                qa.rules.Matches("x", r"^[A-Za-z0-9_]+$"),
                pa.table({"x": ["m²", "A1", "\u0661", "a\u0301"]}),
                ("fails", "passes", "fails", "fails"),
            ),
            (
                qa.rules.Matches("x", r"^[^ \t\r\n](.*[^ \t\r\n])?$"),
                pa.table({"x": ["Bistro\x1f", "Bistro ", "Bistro"]}),
                ("passes", "fails", "passes"),
            ),
        ],
        ids=[
            "decimal-bounds",
            "decimal-set",
            "literal-left",
            "scope",
            "float-boundary",
            "float32-literal",
            "integer-columns",
            "explicit-word-characters",
            "explicit-whitespace",
        ],
    )
    def test_agrees_with_runs_on_explicit_meanings(
        self, rule: Rule, table: pa.Table, verdicts: tuple[str, ...]
    ) -> None:
        failures = qa.FailingRows()
        result = qa.run(
            qa.Suite("s", dataset=qa.sources.InMemory(table), checks=[rule]),
            runtime=PolarsRuntime(),
            failing_rows=failures,
        ).checks[0]
        tried = qa.testing.evaluate(rule, table)

        assert result.error is None
        assert tried.verdicts == verdicts
        assert tried.passed == (result.status is qa.Status.PASSED)
        assert tried.outcome.failing == result.failing
        assert tried.outcome.skipped == result.skipped
        assert tried.outcome.message == result.message
        captured = failures.for_check(rule)
        assert captured.select(table.column_names).to_pylist() == [
            table.to_pylist()[i] for i in tried.failing
        ]

    @pytest.mark.parametrize(
        ("rule", "table"),
        [
            (qa.rules.Between("x", 0, 99.5), pa.table({"x": [99]})),
            (qa.rules.Satisfies(ir.col("x").lt(2**53 + 1)), pa.table({"x": [1.0]})),
            (
                qa.rules.Satisfies(ir.col("x").eq(Decimal("0.1"))),
                pa.table({"x": [0.1]}),
            ),
            (
                qa.rules.Satisfies(ir.col("x").eq(ir.col("y"))),
                pa.table({"x": [2**53 + 1], "y": [float(2**53)]}),
            ),
            (
                qa.rules.Satisfies(ir.col("x").eq(ir.col("y").add(1.0))),
                pa.table({"x": [1], "y": [0.0]}),
            ),
            (qa.rules.Satisfies(ir.lit(1).eq(1.0)), pa.table({"x": [1]})),
            (
                qa.rules.NotNull("x", where=ir.col("x").lt(2**53 + 1)),
                pa.table({"x": [1.0]}),
            ),
        ],
        ids=[
            "fractional-integer",
            "large-float",
            "inexact-decimal",
            "mixed-columns",
            "mixed-expression",
            "mixed-literals",
            "scope",
        ],
    )
    def test_raises_the_same_numeric_error_as_a_run(
        self, rule: Rule, table: pa.Table
    ) -> None:
        result = qa.run(
            qa.Suite("s", dataset=qa.sources.InMemory(table), checks=[rule]),
            runtime=PolarsRuntime(),
        ).checks[0]

        assert result.status is qa.Status.ERROR
        assert result.error is not None
        with pytest.raises(IRTypeError) as excinfo:
            qa.testing.evaluate(rule, table)
        reason = f"Could not compute the check: {excinfo.value}. "
        assert result.error.message.startswith(reason)
