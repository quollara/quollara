# Absent

<!-- live -->

`Absent(column)` checks that a column has no value. It is the opposite of
[`NotNull`](not-null.md), and is usually given `where=`, for a value that
must be missing in some rows, such as a cancellation reason on an order that
was not cancelled, or for a column that must stay empty.

## Example

The green taxi trips that New York City's Taxi and Limousine Commission
(TLC) publishes each month, the data of
[your first real run](../getting-started.md), have an `ehail_fee` column
that no trip uses. A team that expects it to stay empty can say so:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
suite = qa.Suite(
    "green_taxi_trips", dataset=trips, checks=[qa.rules.Absent("ehail_fee")]
)
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
green_taxi_trips: PASSED

Summary
  Checks            1 passed, 0 warned, 0 failed, 0 errors (1 check)
  Rows read         56551
  Suite version     40fc1a84976d

Data
  Dataset           green_tripdata_2024-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Source kind       file
  Data as of        2026-11-24T20:03:08+00:00
  Modified at       2024-03-21T15:35:45+00:00
  Fingerprint       sha256 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Status   Check                  Observed   Required   Failing
─────────────────────────────────────────────────────────────
PASSED   absent:ehail_fee           100%       100%         0
         ehail_fee is missing

Run
  Run ID            10ff0900-0136-42ca-af92-70bd83080256
  Started at        2026-11-24T20:03:07+00:00
  Duration          1.25 s
  Runtime           polars
  Quollara version  0.1.0
```

None of the 56,551 trips of January 2024 has an e-hail fee, so the check
passes. If a month's file had one, the check would fail and say how many
trips had it.

## Missing values

`Absent` judges missing values, so it skips no row. A row passes when the
column is missing, and fails when it holds any value, an empty string
included.

Missing is what the suite counts as missing: by default no value, or a
floating-point NaN, so rows with no price or a NaN price pass. Zero,
infinities and text values still fail. A suite with `missing=[]` counts a
NaN as a value (see [what counts as missing](../checks.md#what-counts-as-missing)).

## Options

`where=` limits the check to the rows where the value must be missing, such
as a cancellation reason on an order that was not cancelled;
[checks on some of the rows](../some-rows.md) explains it:

```python
from quollara.core import ir

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3],
        "status": ["paid", "cancelled", "paid"],
        "cancel_reason": [None, "fraud", "fraud"],
    },
    name="orders",
)
check = qa.rules.Absent("cancel_reason", where=ir.col("status").ne("cancelled"))
orders_suite = qa.Suite("orders", dataset=orders, checks=[check])
result = qa.run(orders_suite, runtime=PolarsRuntime())
print(result.check(check).statement)
print(result.check(check).message)
```

```text
For rows where status is not 'cancelled', cancel_reason is missing
1 of 2 rows has cancel_reason
```

The check applies to the two orders that were not cancelled, and order 3 has
a cancellation reason, so it fails. The cancelled order is out of scope, so
its reason is not judged.

`mostly=` tolerates a share of rows with a value. The options every rule
shares are explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the rows in scope that hold a value, here among the
orders:

```python
failures = qa.FailingRows()
qa.run(orders_suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(check).to_pylist():
    print(row)
```

```text
{'order_id': 3, 'status': 'paid', 'cancel_reason': 'fraud'}
```
