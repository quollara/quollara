# The built-in rules

The built-in rules check rows. Each one judges the values in one or more
columns of every row, and can show the rows that fail. A rule may compare rows
to reach its verdict: `Unique`, for example, fails every row of a group of
duplicates. Checks on a dataset as a whole, such as a minimum number of rows,
and checks on the structure of a file are not built-in rules.

Each rule covers one kind of promise, and no two rules overlap, so there is
one way to say each thing. Each rule's page shows how to use it, with an
example and its report. When no rule fits, `Satisfies` takes a condition of
your own. [What every check shares](../checks.md) explains the options and
behavior common to all of them.

| Rule | Checks that |
| --- | --- |
| [`NotNull(column)`](not-null.md) | the column has no missing values |
| [`Absent(column)`](absent.md) | the column has no value, usually with `where=` |
| [`Unique(columns)`](unique.md) | each value, or combination of values, appears once |
| [`InSet(column, values)`](in-set.md) | values are among the allowed ones; with several columns, combinations are |
| [`NotInSet(column, values)`](not-in-set.md) | values are none of the forbidden ones, such as placeholders; with several columns, combinations are |
| [`Between(column, low=, high=)`](between.md) | values are within the bounds |
| [`Matches(column, pattern)`](matches.md) | text matches a regular expression |
| [`NotMatches(column, pattern)`](not-matches.md) | text does not match a regular expression |
| [`LengthBetween(column, low=, high=)`](length-between.md) | text has a number of characters within the bounds |
| [`DateFormat(column, format)`](date-format.md) | text is a real date written in a format, such as `"%d/%m/%Y"` |
| [`ColumnsAscending(columns)`](columns-ascending.md) | values never go down from one column to a later one, such as an order's timestamps |
| [`ColumnsEqual(columns)`](columns-equal.md) | the columns hold the same value |
| [`SumEquals(columns, total)`](sum-equals.md) | the columns add up to a column, or a number |
| [`AllOrNone(columns)`](all-or-none.md) | the columns are all present or all missing |
| [`Satisfies(condition)`](satisfies.md) | every row satisfies a condition of your own |

Here four rules check one table of orders, and each finds the one row that
breaks it:

```python
from datetime import date
from decimal import Decimal

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime
from quollara.core import ir

orders = qa.sources.InMemory(
    {
        "status": ["paid", "cancelled", "paid"],
        "cancel_reason": [None, "fraud", "fraud"],
        "created_at": [date(2026, 10, 1), date(2026, 10, 1), date(2026, 10, 2)],
        "shipped_at": [date(2026, 10, 3), None, date(2026, 10, 1)],
        "country": ["CA", "US", "CA"],
        "currency": ["CAD", "USD", "USD"],
        "subtotal": [Decimal("10.00"), Decimal("5.00"), Decimal("2.50")],
        "tax": [Decimal("1.30"), Decimal("0.65"), Decimal("0.33")],
        "total": [Decimal("11.30"), Decimal("5.65"), Decimal("2.84")],
    },
    name="orders",
)
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[
        qa.rules.ColumnsAscending(["created_at", "shipped_at"]),
        qa.rules.SumEquals(["subtotal", "tax"], "total"),
        qa.rules.InSet(["country", "currency"], [("CA", "CAD"), ("US", "USD")]),
        qa.rules.Absent("cancel_reason", where=ir.col("status").ne("cancelled")),
    ],
)
for check in qa.run(suite, runtime=PolarsRuntime()).checks:
    print(f"{check.check_id}: {check.failing} failing")
```

```text
columns_ascending:created_at,shipped_at: 1 failing
sum_equals:subtotal,tax,total: 1 failing
in_set:country,currency: 1 failing
absent:cancel_reason: 1 failing
```
