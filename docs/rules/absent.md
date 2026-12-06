# Absent

<!-- live -->

Absent requires a field to be missing on the selected rows. A present value
fails the check. Use it for an unused feed field or a value that a business
process should only populate in a particular state.

## Unused fields

Check whether the legacy taxi fee field is empty.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
rule = qa.rules.Absent("ehail_fee")
suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[rule])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
check = result.check(rule)
print(f"Status:      {check.status.value}")
print(f"Applies to:  {check.applies_to} rows")
print(f"Failing:     {check.failing}")
print(f"Skipped:     {check.skipped}")
```

```text
Status:      passed
Applies to:  56551 rows
Failing:     0
Skipped:     0
```

## Conditional absence

Require the cancellation reason to be empty on orders still in progress.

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
check = qa.rules.Absent(
    "cancel_reason",
    where=ir.col("status").ne("cancelled"),
)
orders_suite = qa.Suite("orders", dataset=orders, checks=[check])
result = qa.run(orders_suite, runtime=PolarsRuntime())
print(f"Statement:  {result.check(check).statement}")
print(f"Message:    {result.check(check).message}")
```

```text
Statement:  For rows where status is not 'cancelled', cancel_reason is missing
Message:    1 of 2 rows has cancel_reason
```

## Failing rows

Inspect the order carrying an unexpected reason.

```python
failures = qa.FailingRows(limit=1)
qa.run(orders_suite, runtime=PolarsRuntime(), failing_rows=failures)
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Failing rows:
  {'order_id': 3, 'status': 'paid', 'cancel_reason': 'fraud'}
```

An empty text string in memory is present unless a marker makes it missing.
None is always missing. Use `mostly=` for a passing-share threshold and
[`NotNull`](not-null.md) when the field is required. [Check
options](../checks.md) describes both options.
