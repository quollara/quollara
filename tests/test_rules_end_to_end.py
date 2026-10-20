"""Built-in rules through qa.run and the Polars runtime, on Toronto-shaped data."""

import math
from datetime import date

import pytest

import quollara as qa
from quollara.core import ir
from quollara.core.rule import Rule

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


def run(*checks: Rule) -> tuple[qa.RunResult, qa.export.Memory]:
    failures = qa.export.Memory()
    suite = qa.Suite("licences", dataset=LICENCES, checks=checks)
    return qa.run(suite, failing_rows=failures), failures


def test_in_set() -> None:
    rule = qa.rules.InSet("Category", ["TOW TRUCK OWNER", "BUILDING RENOVATOR"])

    result, failures = run(rule)

    check = result.check(rule)
    assert check.status is qa.Status.FAILED
    assert (check.observed, check.failing_count, check.exported_rows) == (0.75, 1, 1)
    assert failures.for_check(rule).column("Category").to_pylist() == ["TAXI"]


def test_between_reports_the_values_found() -> None:
    rule = qa.rules.Between("Ward", 1, 25)

    result, failures = run(rule)

    check = result.check(rule)
    assert (
        check.message == "2 of 4 values are outside [1, 25]; values range from 0 to 99"
    )
    assert failures.for_check(rule).column("Ward").to_pylist() == [99, 0]


def test_between_treats_nan_as_the_largest_number() -> None:
    rule = qa.rules.Between("Score", high=10.0)

    result, failures = run(rule)

    assert result.check(rule).failing_count == 1
    (score,) = failures.for_check(rule).column("Score").to_pylist()
    assert isinstance(score, float)
    assert math.isnan(score)


def test_between_one_sided_on_dates() -> None:
    rule = qa.rules.Between("Issued", low=date(2000, 1, 1))

    result, _ = run(rule)

    assert result.check(rule).message == (
        "1 of 4 values are below 2000-01-01; values range from 1999-12-31 to 2021-05-01"
    )


def test_between_with_incomparable_bounds_is_an_error() -> None:
    rule = qa.rules.Between("Ward", low="1")

    result, _ = run(rule)

    assert (
        result.check(rule).error
        == "ge cannot compare col('Ward') (int64) with '1' (string)"
    )


def test_unique_ignores_null_keys_and_exports_every_duplicate() -> None:
    rule = qa.rules.Unique("Licence No.")

    result, failures = run(rule)

    check = result.check(rule)
    assert (check.failing_count, check.exported_rows) == (2, 2)
    assert failures.for_check(rule).column("Licence No.").to_pylist() == [
        "B02-4741962",
        "B02-4741962",
    ]


def test_unique_over_several_columns() -> None:
    rule = qa.rules.Unique(["Category", "Licence No."])

    result, _ = run(rule)

    assert result.check(rule).message == "2 of 4 rows have a duplicate"


def test_row_count() -> None:
    result, failures = run(
        qa.rules.RowCount(min=1), qa.rules.RowCount(max=3, name="small")
    )

    assert result.check("row_count").status is qa.Status.PASSED
    assert result.check("small").message == "found 5 rows"
    assert failures.check_ids == ()


def test_matches_the_real_toronto_shapes() -> None:
    phone = qa.rules.Matches("Business Phone", PHONE)
    postal = qa.rules.Matches("Licence Address Line 3", POSTAL_CODE)

    result, failures = run(phone, postal)

    assert failures.for_check(phone).column("Business Phone").to_pylist() == ["CELL"]
    assert failures.for_check(postal).column("Licence Address Line 3").to_pylist() == [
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
        (qa.rules.RowCount(min=1), None, ()),
    ],
    ids=lambda value: value.check_id if isinstance(value, Rule) else None,
)
def test_each_rule_reports_the_rows_it_skipped_for_a_missing_value(
    rule: Rule, skipped: int | None, missing_columns: tuple[str, ...]
) -> None:
    result, _ = run(rule)

    check = result.check(rule)
    assert (check.skipped, check.missing_columns) == (skipped, missing_columns)


def test_satisfies_compares_columns_and_skips_rows_it_cannot_decide() -> None:
    issued_since_2000 = ir.col("Issued").ge(date(2000, 1, 1))
    rule = qa.rules.Satisfies(issued_since_2000 & ir.col("Ward").le(25))

    result, failures = run(rule)

    check = result.check(rule)
    # Issued: 2018, 2017, 1999, missing, 2021; Ward: 5, 99, missing, 25, 0.
    # 1999 and a missing ward is false whatever the ward; a missing date and
    # ward 25 cannot be decided, so that row is skipped.
    assert check.status is qa.Status.FAILED
    assert (check.failing_count, check.skipped) == (2, 1)
    assert check.missing_columns == ("Issued",)
    assert check.message == "2 of 4 rows do not satisfy it"
    assert failures.for_check(rule).column("Ward").to_pylist() == [99, None]
