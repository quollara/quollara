import math
from datetime import date
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest

import quollara as qa
from quollara.core import ir
from quollara.core.rule import Rule
from quollara.runtimes.polars import PolarsRuntime

# Patterns are user policy, defined here as a user would define them.
PHONE = (
    r"^(\+?1[ .-]?)?(\([2-9][0-9]{2}\)|[2-9][0-9]{2})[ .-]?[2-9][0-9]{2}[ .-]?[0-9]{4}$"
)


POSTAL_CODE = (
    r"^[ABCEGHJ-NPRSTVXY][0-9][ABCEGHJ-NPRSTV-Z] ?[0-9][ABCEGHJ-NPRSTV-Z][0-9]$"
)


LICENCES = qa.sources.InMemory(
    {
        "Licence No.": [
            "B02-4741962",
            "B02-4728645",
            "B02-4807677",
            "B02-4741962",
            None,
        ],
        "Category": [
            "TOW TRUCK OWNER",
            "BUILDING RENOVATOR",
            "TAXI",
            "TOW TRUCK OWNER",
            None,
        ],
        "Business Phone": ["4166650062", None, "CELL", "416-665-0062", None],
        "Licence Address Line 3": ["M5A 3K8", "L0C", "M9V 1C1", None, "D1A 1A1"],
        "Ward": [5, 99, None, 25, 0],
        "Score": [1.5, math.nan, None, 2.0, 0.5],
        "Issued": [
            date(2018, 1, 18),
            date(2017, 9, 8),
            date(1999, 12, 31),
            None,
            date(2021, 5, 1),
        ],
    },
    name="licences",
)


def run(
    *checks: Rule, missing: qa.Missing | None = None
) -> tuple[qa.RunResult, qa.FailingRows]:
    failures = qa.FailingRows()
    suite = qa.Suite(
        "licences",
        dataset=LICENCES,
        checks=checks,
        missing=qa.Missing() if missing is None else missing,
    )
    return qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures), failures


class TestBuiltInRules:
    def test_dates_arithmetic_and_category_counts_work_with_existing_rules(
        self,
    ) -> None:
        table = pa.table(
            {
                "date": ["2024-02-29", "2025-02-29", None],
                "current": [85, 81, 2],
                "proactive": [64, 80, 2],
                "reactive": [0, 1, 0],
                "area_count": [1, 1, 0],
                "area": ["3", "N/A", None],
            }
        )
        failures = qa.FailingRows()
        result = qa.run(
            qa.Suite(
                "row expressions",
                dataset=qa.sources.InMemory(table),
                checks=[
                    qa.rules.Satisfies(ir.col("date").is_valid_date(), name="dates"),
                    qa.rules.Satisfies(
                        ir.col("current").eq(ir.col("proactive") + ir.col("reactive")),
                        name="scores",
                    ),
                    qa.rules.Satisfies(
                        ir.col("area_count").eq(
                            ir.count_true(ir.col("area").is_in(["0", "1", "2", "3"]))
                        ),
                        name="areas",
                    ),
                ],
            ),
            runtime=PolarsRuntime(),
            failing_rows=failures,
        )
        assert [check.status for check in result.checks] == [qa.Status.FAILED] * 3
        assert [check.failing for check in result.checks] == [1, 1, 1]
        assert result.checks[0].skipped == 1

    def test_in_set_captures_the_values_outside_the_set(self) -> None:
        rule = qa.rules.InSet("Category", ["TOW TRUCK OWNER", "BUILDING RENOVATOR"])

        result, failures = run(rule)

        check = result.check(rule)
        assert check.status is qa.Status.FAILED
        assert (
            check.observed,
            check.failing,
            failures.for_check(rule).num_rows,
        ) == (
            0.75,
            1,
            1,
        )
        assert failures.for_check(rule).column("Category").to_pylist() == ["TAXI"]

    def test_between_reports_the_values_found(self) -> None:
        rule = qa.rules.Between("Ward", 1, 25)

        result, failures = run(rule)

        check = result.check(rule)
        assert (
            check.message
            == "2 of 4 values are outside [1, 25]; values range from 0 to 99"
        )
        assert failures.for_check(rule).column("Ward").to_pylist() == [99, 0]

    def test_between_skips_a_nan_as_missing_by_default(self) -> None:
        rule = qa.rules.Between("Score", high=10.0)

        result, _ = run(rule)

        check = result.check(rule)
        assert (check.failing, check.skipped) == (0, 2)
        assert check.missing_columns == ("Score",)

    def test_between_treats_a_nan_declared_a_value_as_the_largest_number(
        self,
    ) -> None:
        rule = qa.rules.Between("Score", high=10.0)

        result, failures = run(rule, missing=qa.Missing([]))

        check = result.check(rule)
        assert check.failing == 1
        assert check.message is not None
        assert ": it is not a number" in check.message
        (score,) = failures.for_check(rule).column("Score").to_pylist()
        assert isinstance(score, float)
        assert math.isnan(score)

    def test_between_one_sided_on_dates(self) -> None:
        rule = qa.rules.Between("Issued", low=date(2000, 1, 1))

        result, _ = run(rule)

        assert result.check(rule).message == (
            "1 of 4 values is below 2000-01-01; values range from 1999-12-31 to "
            "2021-05-01"
        )

    def test_between_with_incomparable_bounds_is_an_error(self) -> None:
        rule = qa.rules.Between("Ward", low="1")

        result, _ = run(rule)

        error = result.check(rule).error
        assert error is not None
        assert (error.type, error.message) == (
            qa.ErrorType.INVALID_DEFINITION,
            "Could not compute the check: ge cannot compare col('Ward') (int64) "
            "with '1' (string). Fix the definition and run again.",
        )

    def test_unique_ignores_null_keys_and_captures_every_duplicate(self) -> None:
        rule = qa.rules.Unique("Licence No.")

        result, failures = run(rule)

        check = result.check(rule)
        assert (check.failing, failures.for_check(rule).num_rows) == (2, 2)
        assert failures.for_check(rule).column("Licence No.").to_pylist() == [
            "B02-4741962",
            "B02-4741962",
        ]

    def test_unique_over_several_columns(self) -> None:
        rule = qa.rules.Unique(["Category", "Licence No."])

        result, _ = run(rule)

        assert result.check(rule).message == "2 of 4 rows have a duplicate"

    def test_matches_real_world_identifier_shapes(self) -> None:
        phone = qa.rules.Matches("Business Phone", PHONE)
        postal = qa.rules.Matches("Licence Address Line 3", POSTAL_CODE)

        result, failures = run(phone, postal)

        assert failures.for_check(phone).column("Business Phone").to_pylist() == [
            "CELL"
        ]
        assert failures.for_check(postal).column(
            "Licence Address Line 3"
        ).to_pylist() == [
            "L0C",
            "D1A 1A1",
        ]
        assert result.check(postal).message == "2 of 4 values do not match"

    @pytest.mark.parametrize(
        ("rule", "skipped", "missing_columns"),
        [
            (qa.rules.NotNull("Ward"), 0, ()),
            (qa.rules.InSet("Category", ["TAXI"]), 1, ("Category",)),
            (qa.rules.Matches("Business Phone", PHONE), 2, ("Business Phone",)),
            (qa.rules.Between("Ward", 1, 25), 1, ("Ward",)),
            (qa.rules.Unique("Licence No."), 1, ("Licence No.",)),
            (qa.rules.Unique(["Licence No.", "Ward"]), 2, ("Licence No.", "Ward")),
            (qa.rules.Unique(["Category", "Issued"]), 2, ("Category", "Issued")),
        ],
        ids=lambda value: value.check_id if isinstance(value, Rule) else None,
    )
    def test_each_rule_reports_the_rows_it_skipped_for_a_missing_value(
        self, rule: Rule, skipped: int | None, missing_columns: tuple[str, ...]
    ) -> None:
        result, _ = run(rule)

        check = result.check(rule)
        assert (check.skipped, check.missing_columns) == (skipped, missing_columns)

    def test_satisfies_compares_columns_and_skips_rows_it_cannot_decide(self) -> None:
        issued_since_2000 = ir.col("Issued").ge(date(2000, 1, 1))
        rule = qa.rules.Satisfies(issued_since_2000 & ir.col("Ward").le(25))

        result, failures = run(rule)

        check = result.check(rule)
        # Issued: 2018, 2017, 1999, missing, 2021; Ward: 5, 99, missing, 25, 0.
        # 1999 and a missing ward is false whatever the ward; a missing date and
        # ward 25 cannot be decided, so that row is skipped.
        assert check.status is qa.Status.FAILED
        assert (check.failing, check.skipped) == (2, 1)
        assert check.missing_columns == ("Issued",)
        assert check.message == "2 of 4 rows do not satisfy it"
        assert failures.for_check(rule).column("Ward").to_pylist() == [99, None]

    @pytest.mark.parametrize(
        ("rule", "column", "failing", "skipped"),
        [
            (
                qa.rules.Between("Ward", low=0, include_low=False),
                "Ward",
                [0],
                1,
            ),
            (
                qa.rules.Between("Ward", 5, 25, include_high=False),
                "Ward",
                [99, 25, 0],
                1,
            ),
            (
                qa.rules.NotInSet("Business Phone", ["CELL"]),
                "Business Phone",
                ["CELL"],
                2,
            ),
            (
                qa.rules.NotMatches("Licence No.", "^B02-48"),
                "Licence No.",
                ["B02-4807677"],
                1,
            ),
            (
                qa.rules.LengthBetween("Licence Address Line 3", 7, 7),
                "Licence Address Line 3",
                ["L0C"],
                1,
            ),
        ],
        ids=lambda value: value.check_id if isinstance(value, Rule) else None,
    )
    def test_value_rules_capture_the_rows_they_count(
        self, rule: Rule, column: str, failing: list[object], skipped: int
    ) -> None:
        result, failures = run(rule)

        check = result.check(rule)
        assert check.status is qa.Status.FAILED
        assert (check.failing, check.skipped) == (len(failing), skipped)
        assert failures.for_check(rule).column(column).to_pylist() == failing


def money(*values: str | None) -> "pa.Array[Any]":
    decimals = [None if value is None else Decimal(value) for value in values]
    return pa.array(decimals, pa.decimal128(6, 2))


ORDERS = qa.sources.InMemory(
    pa.table(
        {
            "order_id": [1, 2, 3, 4, 5],
            "status": ["paid", "paid", "cancelled", "paid", "paid"],
            "cancel_reason": [None, "fraud", "fraud", None, None],
            "created": [date(2026, 10, 1)] * 5,
            "paid": [
                date(2026, 10, 1),
                date(2026, 9, 30),
                None,
                None,
                date(2026, 10, 2),
            ],
            "shipped": [date(2026, 10, 3), None, None, date(2026, 9, 1), None],
            "country": ["CA", "US", "CA", "US", None],
            "currency": ["CAD", "USD", "USD", "USD", "CAD"],
            "ship_to": ["CA", "US", "CA", "CA", "US"],
            "subtotal": money("10.00", "5.00", "1.00", "2.50", None),
            "tax": money("1.30", "0.65", "0.13", "0.33", "0.10"),
            # Order 4 does not add up; order 5 has no subtotal.
            "total": money("11.30", "5.65", "1.13", "2.84", "1.00"),
            "promo_start": [date(2026, 10, 1), None, None, date(2026, 10, 1), None],
            "promo_end": [date(2026, 10, 8), None, date(2026, 10, 8), None, None],
        }
    ),
    name="orders",
)


class TestRulesAcrossColumns:
    @pytest.mark.parametrize(
        ("rule", "failing", "skipped"),
        [
            # Order 2 was paid before it was created; order 4 shipped before
            # it was created, with no payment between: every pair is judged.
            # Order 3 has only its creation date, so it is skipped.
            (qa.rules.ColumnsAscending(["created", "paid", "shipped"]), [2, 4], 1),
            (qa.rules.ColumnsEqual(["country", "ship_to"]), [4], 1),
            (qa.rules.SumEquals(["subtotal", "tax"], "total"), [4], 1),
            (qa.rules.AllOrNone(["promo_start", "promo_end"]), [3, 4], 0),
            (
                qa.rules.Absent(
                    "cancel_reason", where=ir.col("status").ne("cancelled")
                ),
                [2],
                0,
            ),
            (
                qa.rules.InSet(["country", "currency"], [("CA", "CAD"), ("US", "USD")]),
                [3],
                1,
            ),
            (qa.rules.NotInSet(["country", "currency"], [("CA", "USD")]), [3], 1),
        ],
        ids=lambda value: value.check_id if isinstance(value, Rule) else None,
    )
    def test_rules_capture_the_rows_they_count(
        self, rule: Rule, failing: list[int], skipped: int
    ) -> None:
        failures = qa.FailingRows()
        suite = qa.Suite("orders", dataset=ORDERS, checks=[rule])

        check = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures).check(
            rule
        )

        assert check.status is qa.Status.FAILED
        assert (check.failing, check.skipped) == (len(failing), skipped)
        assert failures.for_check(rule).column("order_id").to_pylist() == failing


class TestRulesOnNumbersAndDates:
    def test_a_float_sum_is_compared_up_to_rounding_and_a_tolerance(self) -> None:
        # Weights to the gram, stored as floats: only the 0.5 kg slip is real.
        # Taxes kept to 4 places, totals to the cent: the data rounds too.
        data = qa.sources.InMemory(
            {
                "item_kg": [0.1, 1.234, 19.99, 2.5],
                "box_kg": [0.2, 0.05, 0.33, 0.25],
                "shipped_kg": [0.3, 1.284, 20.32, 3.25],
                "net": [19.99, 5.0, 1.0, 2.5],
                "tax": [2.5987, 0.65, 0.13, 0.325],
                "total": [22.59, 5.65, 1.13, 2.83],
            },
            name="parcels",
        )
        exact = qa.rules.SumEquals(["item_kg", "box_kg"], "shipped_kg")
        rounded = qa.rules.SumEquals(["net", "tax"], "total", within=0.005)
        failures = qa.FailingRows()

        result = qa.run(
            qa.Suite("parcels", dataset=data, checks=[exact, rounded]),
            runtime=PolarsRuntime(),
            failing_rows=failures,
        )

        assert failures.for_check(exact)["shipped_kg"].to_pylist() == [3.25]
        assert result.check(rounded).status is qa.Status.PASSED
        assert (
            result.check(exact).statement == "item_kg + box_kg = shipped_kg. "
            "Rows missing any of these values are skipped."
        )

    def test_date_format_captures_the_values_not_written_so(self) -> None:
        data = qa.sources.InMemory(
            {
                "order_date": [
                    "29/02/2024",
                    "31/09/2026",
                    "2026-09-01",
                    None,
                    "01/09/2026",
                ]
            },
            name="orders",
        )
        rule = qa.rules.DateFormat("order_date", "%d/%m/%Y")
        failures = qa.FailingRows()

        check = qa.run(
            qa.Suite("orders", dataset=data, checks=[rule]),
            runtime=PolarsRuntime(),
            failing_rows=failures,
        ).check(rule)

        assert (check.failing, check.skipped) == (2, 1)
        assert check.message == "2 of 4 values are not dates written DD/MM/YYYY"
        assert failures.for_check(rule)["order_date"].to_pylist() == [
            "31/09/2026",
            "2026-09-01",
        ]
