# Tutorial

<!-- live -->

A monthly fare report depends on complete passenger counts, plausible fares and
timestamps in order. A suite checks those requirements before an analyst uses
the trips. The result identifies which records need review.

Use Python 3.12 or later with Quollara installed and an internet connection.

## Monthly file

Declare the January 2024 green taxi Parquet file published by the NYC Taxi and
Limousine Commission.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
```

## Fare requirements

Apply a rule to each requirement in the fare report.

```python
suite = qa.Suite(
    "green_taxi_trips",
    dataset=trips,
    checks=[
        qa.rules.NotNull("passenger_count"),
        qa.rules.Between("fare_amount", 0, None),
        qa.rules.ColumnsAscending(
            ["lpep_pickup_datetime", "lpep_dropoff_datetime"],
            name="dropoff_after_pickup",
        ),
    ],
)
```

Drop-off may equal pickup. Use `strict=True` when the business requirement
calls for elapsed time.

## Check descriptions

Review the descriptions with the data owner before running the suite.

```python
for check in suite.checks:
    print(f"{check.check_id}: {check.describe()}")
```

```text
not_null:passenger_count: passenger_count has no missing values
between:fare_amount: fare_amount is at least 0. Rows missing fare_amount are skipped.
dropoff_after_pickup: lpep_pickup_datetime ≤ lpep_dropoff_datetime, where both are present. Rows with fewer than two present values are skipped.
```

A range check skips a missing fare. Add a presence check if the report requires
a fare on every trip.

## Run and report

Run the suite with Polars and request a small sample for investigation.

```python
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
qa.report.show(result)
```

```text
green_taxi_trips: FAILED

Summary
  Checks            1 passed, 0 warned, 2 failed, 0 errors (3 checks)
  Rows read         56551
  Suite version     3e88beedb58c

Data
  Dataset           green_tripdata_2024-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Source kind       file
  Data as of        2026-11-24T15:31:44+00:00
  Read completed    2026-11-24T15:31:45+00:00
  Modified at       2024-03-21T15:35:45+00:00
  Fingerprint       sha256 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   not_null:passenger_count                                        93.96%       100%      3415
         passenger_count has no missing values
         3415 of 56551 rows are missing passenger_count
FAILED   between:fare_amount                                             99.68%       100%       182
         fare_amount is at least 0. Rows missing fare_amount are
         skipped.
         182 of 56551 values are below 0; values range from -70.0 to
         1422.6
PASSED   dropoff_after_pickup                                              100%       100%         0
         lpep_pickup_datetime ≤ lpep_dropoff_datetime, where both
         are present. Rows with fewer than two present values are
         skipped.

Run
  Run ID            a3cd901b-0686-48a3-a23a-87e08956075a
  Started at        2026-11-24T15:31:43+00:00
  Duration          1.38 s
  Runtime           polars
  Quollara version  0.1.0
```

Use the file fingerprint to identify the bytes behind the report. The check ID
connects each finding to its sample.

## Failing trips

Inspect the fare alongside the total charge for the same trip.

```python
negative = failures.for_check("between:fare_amount")
for trip in negative.to_pylist():
    print(
        trip["lpep_pickup_datetime"],
        trip["fare_amount"],
        trip["total_amount"],
    )
```

```text
2024-01-01 07:54:11 -7.2 -8.7
2024-01-01 08:56:36 -3.7 -5.2
2024-01-01 19:19:50 -3.0 -4.5
```

Ask the data owner whether the feed includes reversals before changing a fare
requirement. See [Results](results.md) for counts and capture options. Use
[Delivery checks](delivery.md) to check the agreed monthly columns.
