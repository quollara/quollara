# Between

<!-- live -->

Between compares present values with one or two inclusive or exclusive bounds.
After row selection, it counts values outside the range and reports the
observed extremes. Use it to flag implausible fares or dates outside an
accounting period.

## Fare limits

Require a nonnegative fare and set a plausible range for passenger counts.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
fare = qa.rules.Between("fare_amount", 0, None)
passengers = qa.rules.Between("passenger_count", 1, 6)
suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[fare, passengers])
result = qa.run(suite, runtime=PolarsRuntime())
for check in result.checks:
    print(check.check_id)
    print(f"  Message:  {check.message}")
```

```text
between:fare_amount
  Message:  182 of 56551 values are below 0; values range from -70.0 to 1422.6
between:passenger_count
  Message:  515 of 53136 values are outside [1, 6]; values range from 0 to 9
```

## Date boundaries

Exclude the start of the next accounting year.

```python
from datetime import date

year = qa.rules.Between(
    "day",
    date(2025, 1, 1),
    date(2026, 1, 1),
    include_high=False,
)
print(f"Statement:  {year.describe()}")
```

```text
Statement:  day is at least 2025-01-01 and less than 2026-01-01. Rows missing day are skipped.
```

## Failing rows

Inspect a bounded sample of out-of-range fares.

```python
failures = qa.FailingRows(limit=3)
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(fare).to_pylist():
    print(f"Pickup:  {row['lpep_pickup_datetime']}")
    print(f"  Fare:   {row['fare_amount']}")
    print(f"  Total:  {row['total_amount']}")
```

```text
Pickup:  2024-01-01 07:54:11
  Fare:   -7.2
  Total:  -8.7
Pickup:  2024-01-01 08:56:36
  Fare:   -3.7
  Total:  -5.2
Pickup:  2024-01-01 19:19:50
  Fare:   -3.0
  Total:  -4.5
```

Supply at least one bound. Endpoints are inclusive by default. Use
`include_low=False` or `include_high=False` for an open endpoint. Use ordered
bounds and compatible literals for the column. Reversed bounds, and equal
bounds with an open endpoint, admit no value: the rule refuses them when you
create it. Numbers of different kinds compare by value, so `1` equals `1.0`
and `Decimal("2")` is greater than `1.5`. Quollara checks column-dependent
types against the observed schema. Missing values skip the row. Invalid values
count against the required passing share. Use [`NotNull`](not-null.md) to
require presence. [Conditions](../conditions/write.md#numbers) explains compatible
numeric families and exact comparisons.
