# Built-in rules

A rule defines a data requirement. Applying it to specified columns or a
condition creates a check. After any delivery steps pass, the runtime computes
the checks and each rule decides its outcome. Choose a rule whose statement the
data owner can review.

## Rule selection

Choose a requirement by intent or constructor.

| Rule | Checks that | Missing values |
| --- | --- | --- |
| [`NotNull(column)`](not-null.md) | the column has no missing values | Missing fails |
| [`Absent(column)`](absent.md) | the column has no value, usually with `where=` | Missing passes |
| [`Unique(columns)`](unique.md) | each value, or combination of values, appears once | Incomplete key skips |
| [`InSet(column, values)`](in-set.md) | the value or complete combination belongs to the allowed set | Incomplete key skips |
| [`NotInSet(column, values)`](not-in-set.md) | the value or complete combination falls outside the forbidden set | Incomplete key skips |
| [`Between(column, low=, high=)`](between.md) | values are within the bounds | Missing skips |
| [`Matches(column, pattern)`](matches.md) | text matches a regular expression | Missing skips |
| [`NotMatches(column, pattern)`](not-matches.md) | text does not match a regular expression | Missing skips |
| [`LengthBetween(column, low=, high=)`](length-between.md) | text has a number of characters within the bounds | Missing skips |
| [`DateFormat(column, format)`](date-format.md) | text has valid calendar parts in the stated format, such as `"%d/%m/%Y"` | Missing skips |
| [`ColumnsAscending(columns)`](columns-ascending.md) | values never go down from one column to a later one, such as an order's timestamps | Fewer than two present skips |
| [`ColumnsEqual(columns)`](columns-equal.md) | the columns hold the same value | Fewer than two present skips |
| [`SumEquals(columns, total)`](sum-equals.md) | the columns add up to a column, or a number | Missing operand skips |
| [`AllOrNone(columns)`](all-or-none.md) | the columns are all present or all missing | All missing passes |
| [`Satisfies(condition)`](satisfies.md) | every row satisfies a condition of your own | Missing decision skips |

## Declarations and outcomes

Declare a suite with four rules on a small table of orders.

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
        "created_at": [
            date(2026, 10, 1),
            date(2026, 10, 1),
            date(2026, 10, 2),
        ],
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
        qa.rules.InSet(
            ["country", "currency"],
            [("CA", "CAD"), ("US", "USD")],
        ),
        qa.rules.Absent(
            "cancel_reason",
            where=ir.col("status").ne("cancelled"),
        ),
    ],
)
```

Review each check's sentence before you run it. The sentence is what the check
computes, so a reviewer can agree on it without reading the code.

```python
for check in suite.checks:
    print(check.check_id)
    print(f"  {check.describe()}")
```

```text
columns_ascending:created_at,shipped_at
  created_at ≤ shipped_at, where both are present. Rows with fewer than two present values are skipped.
sum_equals:subtotal,tax,total
  subtotal + tax = total. Rows missing any of these values are skipped.
in_set:country,currency
  (country, currency) is one of ('CA', 'CAD'), ('US', 'USD'). Rows missing any of these values are skipped.
absent:cancel_reason
  For rows where status is not 'cancelled', cancel_reason is missing
```

Then run the suite and read how many rows fail each check.

```python
for check in qa.run(suite, runtime=PolarsRuntime()).checks:
    print(f"{check.check_id}: {check.failing} failing")
```

```text
columns_ascending:created_at,shipped_at: 1 failing
sum_equals:subtotal,tax,total: 1 failing
in_set:country,currency: 1 failing
absent:cancel_reason: 1 failing
```

Use [Schema and row count](../deliveries/schema.md#set-the-minimum-row-count) for minimum batch size. Use [Check
options](../checks.md), [Row selection](../conditions/select-rows.md) and [Testing
checks](../testing.md) to configure and test a requirement.
