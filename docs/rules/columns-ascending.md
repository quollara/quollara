# ColumnsAscending

`ColumnsAscending(columns)` checks that, in each row, values never go down
from one column to a later one. It suits values that happen in order, such as
an order's timestamps, and amounts that must not exceed the next, such as
occupied ≤ capacity.

## Example

An order is created, then paid, then shipped:

```python
from datetime import date

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3, 4],
        "created_at": [date(2026, 10, day) for day in (1, 2, 3, 4)],
        "paid_at": [date(2026, 10, 1), None, date(2026, 10, 2), None],
        "shipped_at": [date(2026, 10, 3), date(2026, 10, 1), None, None],
    },
    name="orders",
)
in_order = qa.rules.ColumnsAscending(["created_at", "paid_at", "shipped_at"])
suite = qa.Suite("orders", dataset=orders, checks=[in_order])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
orders: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         4
  Suite version     0fdf48f87c39

Data
  Dataset           orders
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-11-24T20:03:13+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   columns_ascending:created_at,paid_at,shipped_at                 33.33%       100%         2
         created_at ≤ paid_at ≤ shipped_at, for the values present.
         Rows with fewer than two present values are skipped.
         2 of 3 rows are out of order
         1 row skipped: paid_at or shipped_at is missing

Run
  Run ID            70b48110-669e-4ad9-b604-5cc1f3b2b182
  Started at        2026-11-24T20:03:13+00:00
  Duration          0.01 s
  Runtime           polars
  Quollara version  0.1.0
```

Order 2 shipped before it was created. Its payment date is missing, but the
check still compares the two values it has. Order 3 was paid before it was
created. Order 4 has only one value, so there is nothing to compare, and the
check skips it.

## Comparing values

Every pair of present values is compared, not only neighbours, so a missing
value between two others leaves their pair judged. Values are compared as
they are stored, with no tolerance, and the columns' types must compare with
each other. By default equal values are in order; with `strict=True`, each
value must be greater than the one before, as for a start that must come
before its end.

## Missing values

A row with fewer than two values present is skipped, and reported. To require
the values, add [`NotNull`](not-null.md) for each column.

## Options

`mostly=` tolerates a share of rows out of order, and `where=` limits the
check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose values go down somewhere:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(in_order).to_pylist():
    print(row["order_id"])
```

```text
2
3
```

To compare columns in some other way, write a condition with
[`Satisfies`](satisfies.md).
