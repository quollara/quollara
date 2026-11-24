# Unique

`Unique(columns)` checks that no two rows share a value, or a key across
several columns.

## Example

An order ID appears once, and a customer places at most one order a day:

```python
from datetime import date

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 2, 3],
        "customer_id": [10, 11, 12, 10],
        "order_date": [date(2026, 11, 1)] * 2 + [date(2026, 11, 2)] + [date(2026, 11, 1)],
    },
    name="orders",
)
one_id = qa.rules.Unique("order_id")
one_a_day = qa.rules.Unique(["customer_id", "order_date"])
suite = qa.Suite("orders", dataset=orders, checks=[one_id, one_a_day])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   unique:order_id                                                    50%       100%         2
         order_id is unique. Rows missing order_id are skipped.
         2 of 4 rows have a duplicate
FAILED   unique:customer_id,order_date                                      50%       100%         2
         the combination of customer_id and order_date is unique.
         Rows missing any of these values are skipped.
         2 of 4 rows have a duplicate
```

Order ID 2 appears twice, and customer 10 ordered twice on 1 November. Every
row whose key appears more than once fails, so each duplicated pair counts as
two failing rows.

## Missing values

A row with a missing value in any key column is skipped, and reported. To
require the key, add [`NotNull`](not-null.md) for each of its columns.

## Options

With `where=`, the check compares only the rows in scope, so a key may repeat
between a row in scope and one outside it. `mostly=` tolerates a share of rows
whose key is not unique. The options every rule shares are explained in
[what every check shares](../checks.md).

The order of the key's columns is the order you give, and the check's ID names
them, as in `unique:customer_id,order_date`.

## Failing rows

The failing rows are every row of every repeated key:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(one_id).to_pylist():
    print(row)
```

```text
{'order_id': 2, 'customer_id': 11, 'order_date': datetime.date(2026, 11, 1)}
{'order_id': 2, 'customer_id': 12, 'order_date': datetime.date(2026, 11, 2)}
```
