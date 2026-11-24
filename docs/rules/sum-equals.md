# SumEquals

`SumEquals(columns, total)` checks that, in each row, columns add up to a
column or to a number. It suits amounts that must reconcile, such as
`subtotal + tax = total`, and shares that add up to 100.

## Example

```python
from decimal import Decimal

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "subtotal": [Decimal("10.00"), Decimal("5.00"), Decimal("2.50")],
        "tax": [Decimal("1.30"), Decimal("0.65"), Decimal("0.33")],
        "total": [Decimal("11.30"), Decimal("5.65"), Decimal("2.84")],
        "card_pct": [100, 60, 50],
        "gift_pct": [0, 40, 40],
    },
    name="orders",
)
reconciles = qa.rules.SumEquals(["subtotal", "tax"], "total")
shares = qa.rules.SumEquals(["card_pct", "gift_pct"], 100)
suite = qa.Suite("orders", dataset=orders, checks=[reconciles, shares])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   sum_equals:subtotal,tax,total                                   66.67%       100%         1
         subtotal + tax = total. Rows missing any of these values
         are skipped.
         1 of 3 rows does not add up
FAILED   sum_equals:card_pct,gift_pct                                    66.67%       100%         1
         card_pct + gift_pct = 100. Rows missing any of these values
         are skipped.
         1 of 3 rows does not add up
```

The third order's subtotal and tax add up to 2.83, a cent short of its total,
and its payment shares add up to 90.

## Numbers

Integers and decimals add exactly, so a sum is off by a cent only when the
data is. A sum that does not fit its type, such as an integer overflow, makes
its row invalid, and the check counts it against what it requires.

Floats are compared up to float rounding: the difference that storing and
adding them can cause, which grows with their size, as
[conditions](../conditions.md#numbers) explains. Where the data rounds too,
such as a total kept to the cent, give `within=`, a tolerance added to that:

```python
weights = qa.sources.InMemory(
    {"item_kg": [1.204, 2.5], "box_kg": [0.3, 0.25], "shipped_kg": [1.5, 2.76]},
    name="shipments",
)
weighed = qa.rules.SumEquals(["item_kg", "box_kg"], "shipped_kg", within=0.01)
check = qa.run(qa.Suite("shipments", dataset=weights, checks=[weighed]), runtime=PolarsRuntime()).check(weighed)
print(check.passing, check.failing)
```

```text
2 0
```

The first shipment is 4 grams off, within the tolerance, and the second 10
grams, at its edge. Integers and decimals are exact, and refuse `within=`. The
check's sentence does not say "up to float rounding", since the columns'
types are known only when the data is read.

## Missing values

A row where any of the values is missing is skipped, and reported. To require
the values, add [`NotNull`](not-null.md) for each column.

## Options

`mostly=` tolerates a share of rows that do not add up, and `where=` limits
the check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows that do not add up:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(reconciles).to_pylist():
    print(row["subtotal"], row["tax"], row["total"])
```

```text
2.50 0.33 2.84
```

To compare one column with another, use [`ColumnsEqual`](columns-equal.md).
