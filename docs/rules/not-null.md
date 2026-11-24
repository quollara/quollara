# NotNull

<!-- live -->

`NotNull(column)` checks that a column has a value in every row. A row
fails this check when the column is missing. Use it alongside a rule such
as `InSet` when the value must be both present and allowed.

## Example

Every taxi trip should record how many passengers it carried. This checks
the green taxi trips of January 2024, which New York City's Taxi and
Limousine Commission (TLC) publishes as a Parquet file, the data of
[your first real run](../getting-started.md):

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
check = qa.rules.NotNull("passenger_count")
suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[check])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
green_taxi_trips: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         56551
  Suite version     2b58343d675f

Data
  Dataset           green_tripdata_2024-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Source kind       file
  Data as of        2026-11-24T20:03:15+00:00
  Modified at       2024-03-21T15:35:45+00:00
  Fingerprint       sha256 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Status   Check                                            Observed   Required   Failing
───────────────────────────────────────────────────────────────────────────────────────
FAILED   not_null:passenger_count                           93.96%       100%      3415
         passenger_count has no missing values
         3415 of 56551 rows are missing passenger_count

Run
  Run ID            4b7aa0f1-fe84-4901-a117-32e4d9ce718c
  Started at        2026-11-24T20:03:14+00:00
  Duration          1.25 s
  Runtime           polars
  Quollara version  0.1.0
```

3,415 of the 56,551 trips have no passenger count, so the check fails, with
93.96% of rows passing.

## Missing values

`NotNull` fails a row whose value is missing, as the suite counts it: a row
with no value, and by default one whose value is not a number, a
floating-point NaN, which a price feed may write for an unavailable quote. A
suite with `missing=[]` counts a NaN as a value instead, and one with
`qa.Missing(...)` adds markers of its own, such as `-999` (see
[what counts as missing](../checks.md#what-counts-as-missing)).

```python
prices = [{"price": p} for p in (12.5, None, float("nan"))]
rule = qa.rules.NotNull("price")
print(qa.testing.evaluate(rule, prices).verdicts)
print(qa.testing.evaluate(rule, prices, missing=[]).verdicts)
```

```text
('passes', 'fails', 'fails')
('passes', 'fails', 'passes')
```

Zero, infinities, the text `"NaN"`, and an empty string all count as present,
unless the suite lists them. The CSV reader treats an empty field as missing
(see [files](../sources/files.md#missing-values)).

## Options

`mostly=` tolerates a share of missing values: `NotNull("customer_email",
mostly=0.95)` passes when at least 95% of rows have an email. `where=`
requires the value only in some rows, such as a cancellation reason on
cancelled orders:

```python
from quollara.core import ir

cancellations = qa.sources.InMemory(
    {"status": ["paid", "cancelled"], "cancel_reason": [None, None]}, name="orders"
)
reason = qa.rules.NotNull("cancel_reason", where=ir.col("status").eq("cancelled"))
cancellations_suite = qa.Suite("orders", dataset=cancellations, checks=[reason])
checked = qa.run(cancellations_suite, runtime=PolarsRuntime())
print(checked.check(reason).statement)
print(checked.check(reason).failing)
```

```text
For rows where status is 'cancelled', cancel_reason has no missing values
1
```

The options every rule shares, `severity=`, `name=` and `description=`, are
explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the trips with no passenger count. `qa.FailingRows`
collects them when you ask, here the first three, and this prints when each
trip started, its passenger count and its fare:

```python
failures = qa.FailingRows(limit=3)
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(check).to_pylist():
    print(row["lpep_pickup_datetime"], row["passenger_count"], row["fare_amount"])
```

```text
2024-01-01 00:49:00 None 20.51
2024-01-01 00:36:00 None 16.63
2024-01-01 00:15:00 None 16.0
```

[`Absent`](absent.md) is the opposite rule, for a column that must have no
value, and [`AllOrNone`](all-or-none.md) checks that several columns are all
present or all missing.
