# `NotNull`

<!-- live -->

`NotNull` requires a present value after row selection. Missing values count as
failures. Use it to check completeness before calculating passenger totals.

## Passenger counts

Check for missing passenger counts before aggregating trips.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
rule = qa.rules.NotNull("passenger_count")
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
Status:      failed
Applies to:  56551 rows
Failing:     3415
Skipped:     0
```

## Failing rows

Inspect a few trips with incomplete counts.

```python
print("Failing rows:")
for row in failures.for_check(rule).to_pylist():
    print(f"  Pickup {row['lpep_pickup_datetime']}")
    print(f"    passenger_count:  {row['passenger_count']}")
```

```text
Failing rows:
  Pickup 2024-01-01 00:49:00
    passenger_count:  None
  Pickup 2024-01-01 00:36:00
    passenger_count:  None
  Pickup 2024-01-01 00:15:00
    passenger_count:  None
```

## Conditional presence

Require a reason only for cancelled orders.

```python
from quollara.core import ir

cancellations = qa.sources.InMemory(
    {"status": ["paid", "cancelled"], "cancel_reason": [None, None]},
    name="orders",
)
reason = qa.rules.NotNull(
    "cancel_reason",
    where=ir.col("status").eq("cancelled"),
)
cancellations_suite = qa.Suite(
    "orders",
    dataset=cancellations,
    checks=[reason],
)
checked = qa.run(cancellations_suite, runtime=PolarsRuntime())
print(f"Statement:  {checked.check(reason).statement}")
print(f"Failing:    {checked.check(reason).failing}")
```

```text
Statement:  For rows where status is 'cancelled', cancel_reason has no missing values
Failing:    1
```

None and floating-point NaN count as missing by default. Empty text in memory
is present. The CSV reader treats an empty field as missing. Invalid inputs
count against the passing share. Set `mostly=` to require a minimum level of
completeness. [Check options](../checks.md#what-counts-as-missing) defines what
counts as missing.
