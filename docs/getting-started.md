# Your first real run

<!-- live -->

This page checks a real public dataset from start to finish: every green
taxi trip taken in New York City in January 2024. You will say where the data
is, write three checks, read what each one asks, run them, read the report,
and look at the rows that failed. It takes a few minutes and needs only
`pip install quollara` and a network connection.

## The data

New York City's Taxi and Limousine Commission (TLC) publishes a record of
every trip, one Parquet file per month, on its
[trip record data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page)
page. A month's file appears about two months after the month ends, and is
then left as it is. January 2024's green taxi file holds 56,551 trips, one row
per trip, in 20 columns. The ones this page uses are:

| Column | Holds |
| --- | --- |
| `lpep_pickup_datetime` | when the passenger was picked up |
| `lpep_dropoff_datetime` | when the passenger was dropped off |
| `passenger_count` | how many passengers the driver entered |
| `fare_amount` | the fare, in dollars, before extras and tips |
| `total_amount` | what the passenger was charged in all |

## Say where the data is

A source tells Quollara where the data lives. This one is a file at a URL.
Creating it reads nothing yet; the data is read when the checks run.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
```

## Write the checks

Suppose your team uses these trips to report on fares, and relies on three
things being true: every trip records how many passengers it carried, no fare
is negative, and no trip ends before it starts. Each of those becomes a check.
A check is made from a rule, one of Quollara's built-in kinds of check, given
the column it applies to.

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

`NotNull` requires a value in every row. `Between` requires values within a
range; `None` as the upper bound means there is no upper bound, so this check
asks only that fares are at least 0. `ColumnsAscending` requires the values of
the columns it names to be in order, here pick-up before drop-off.

The suite groups the checks with the data they check, under a name. A
mistake in a check's own definition, such as a range whose lower bound is
above its upper bound, is refused as soon as you write it. Whether each
column exists, and holds values of the right type, is checked when the run
has read the data, before anything is computed.

## Read what each check asks

Every check has an ID, made from its rule and column unless you give it a
`name=`, and describes itself in plain words. Read the descriptions before you
trust the checks: they say what will be computed, including what happens to a
row with a missing value.

```python
for check in suite.checks:
    print(f"{check.check_id}: {check.describe()}")
```

```text
not_null:passenger_count: passenger_count has no missing values
between:fare_amount: fare_amount is at least 0. Rows missing fare_amount are skipped.
dropoff_after_pickup: lpep_pickup_datetime ≤ lpep_dropoff_datetime, where both are present. Rows with fewer than two present values are skipped.
```

The second sentence of the fare check matters: a trip with no fare is skipped
by that check, not failed. Whether a value must be there is a separate
promise, which `NotNull` makes.

## Run the checks

`qa.run` reads the data once and computes every check on that read. The
runtime says what does the computing. `PolarsRuntime()` downloads the file and
computes in your Python process with [Polars](https://pola.rs); a table in a
warehouse would use that warehouse's runtime instead, and the checks would
stay the same. `qa.FailingRows` asks the run to also keep a few of the rows
that failed, here at most three per check.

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

## Read the report

The first line is the verdict: the suite `FAILED`, because at least one check
failed. The report then reads from top to bottom.

The summary counts the checks by outcome and says how many rows were read.
The suite version identifies the exact checks that ran: change a check, and
the version changes with it.

The data section says what was read and when. "Data as of" is when the run
finished copying the file, and "Read completed" when it finished reading the
copy; the report shows the second time only when it falls in a later second.
"Modified at" is when the TLC last wrote the file, as its server reports.
"Consistency" says how the run made sure every check saw the same data: here,
every check was computed on the run's own copy of the file. The fingerprint
is a SHA-256 hash of the file's bytes, so two runs with the same fingerprint
read the same data. "Missing" says which values count as missing; by default
that is no value at all, or a floating-point "not a number".

Each check then shows its status, its sentence, and the facts behind its
outcome. "Observed" is the share of rows that passed, "Required" the share the
check requires, and "Failing" the number of rows that failed. 3,415 trips have
no passenger count, and 182 fares are below 0, the lowest at −70.0 dollars.
Every trip that has both times ends after it starts.

The run section identifies this run, with its own ID and when it ran.

## Look at the failing rows

A result never holds your rows, only counts and facts about them. The rows
that failed are in `failures`, by check. These are the first three trips with
a negative fare:

```python
negative = failures.for_check("between:fare_amount")
for trip in negative.to_pylist():
    print(trip["lpep_pickup_datetime"], trip["fare_amount"], trip["total_amount"])
```

```text
2024-01-01 07:54:11 -7.2 -8.7
2024-01-01 08:56:36 -3.7 -5.2
2024-01-01 19:19:50 -3.0 -4.5
```

Each of these trips was charged a negative total too, which looks like a
reversed charge rather than a typing mistake. A check finds the rows that
break a promise; whether those rows are wrong, or the promise needs an
exception, is for the people who own the data to decide.

## Use the result in a scheduled job

In a job that runs every month, you usually want the job to fail when the
checks do. `raise_for_failures()` raises `qa.ChecksFailedError` when any
check failed, and does nothing when all passed.

```python
try:
    result.raise_for_failures()
except qa.ChecksFailedError as error:
    print(error)
```

```text
suite 'green_taxi_trips' did not pass: 2 of 3 checks did not pass: not_null:passenger_count (failed), between:fare_amount (failed)
```

## Check that each month arrived as agreed

The checks so far look at rows. In a job that runs every month, the file
itself can go wrong too: it may not be there yet, it may not be readable, or
its columns may change. A month whose file is missing has no rows, so no
check on rows would fail.

A delivery says what each month's file must be before any check runs. Here
`qa.delivery.File()` says the file must be there, and `qa.Schema` lists the
columns the team agreed on, in order, with their types: the twenty columns
January 2024 has. The types are [Arrow](https://arrow.apache.org/) types,
written with `pyarrow`, which is how Quollara names column types on every
source; here they are the types the Parquet file stores.
[Which types to write](delivery.md#which-types-to-write) explains how other
sources, such as a database table, translate theirs. The suite is built for
one month, because the file's name holds the month.

```python
from datetime import date

import pyarrow as pa

AGREED_COLUMNS = qa.Schema(
    [
        ("VendorID", pa.int32()),
        ("lpep_pickup_datetime", pa.timestamp("us")),
        ("lpep_dropoff_datetime", pa.timestamp("us")),
        ("store_and_fwd_flag", pa.string()),
        ("RatecodeID", pa.int64()),
        ("PULocationID", pa.int32()),
        ("DOLocationID", pa.int32()),
        ("passenger_count", pa.int64()),
        ("trip_distance", pa.float64()),
        ("fare_amount", pa.float64()),
        ("extra", pa.float64()),
        ("mta_tax", pa.float64()),
        ("tip_amount", pa.float64()),
        ("tolls_amount", pa.float64()),
        ("ehail_fee", pa.float64()),
        ("improvement_surcharge", pa.float64()),
        ("total_amount", pa.float64()),
        ("payment_type", pa.int64()),
        ("trip_type", pa.int64()),
        ("congestion_surcharge", pa.float64()),
    ]
)


def monthly_trips(month: date) -> qa.Suite:
    return qa.Suite(
        "green_taxi_trips_monthly",
        dataset=qa.sources.File(
            "https://d37ci6vzurychx.cloudfront.net/trip-data/"
            f"green_tripdata_{month:%Y-%m}.parquet"
        ),
        delivery=qa.Delivery(
            availability=qa.delivery.File(),
            expected_schema=AGREED_COLUMNS,
        ),
        checks=[
            qa.rules.NotNull("passenger_count"),
            qa.rules.Between("fare_amount", 0, None),
        ],
    )


for month in (date(2024, 1, 1), date(2025, 1, 1)):
    monthly = qa.run(monthly_trips(month), runtime=PolarsRuntime())
    print(f"{month:%Y-%m}: delivery {monthly.delivery.status}, run {monthly.status}")
```

```text
2024-01: delivery passed, run failed
2025-01: delivery failed, run failed
```

January 2024's file is as agreed, so its checks ran, and the run failed for
the reasons you saw above. January 2025's file is not as agreed. Its report
says why:

```python
qa.report.show(monthly)
```

```text
green_taxi_trips_monthly: FAILED

Summary
  Checks            0 passed, 0 warned, 0 failed, 0 errors, 2 not run (2 checks)
  Delivery          FAILED
  Rows read         48326
  Suite version     efd23848fb10

Delivery
  Expected          green_tripdata_2025-01.parquet is there
  Looked at         2026-11-24T16:52:45+00:00
  Availability      PASSED
  File              https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2025-01.parquet
  Size              1178451 bytes
  Modified at       2025-04-23T16:31:56+00:00
  SHA-256           84f3a121667157efcbf012c3566a6065df6f8e0312c678cb2f29cd72cc9c0f10
  Readable          PASSED
  Expected schema   FAILED
  Reason            columns_mismatch
  Mismatch          extra column cbd_congestion_fee
  Rows              NOT RUN
  Delivery version  1f4d48f6fe6f

Data
  Dataset           green_tripdata_2025-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2025-01.parquet
  Source kind       file
  Data as of        2026-11-24T16:52:51+00:00
  Modified at       2025-04-23T16:31:56+00:00
  Fingerprint       sha256 84f3a121667157efcbf012c3566a6065df6f8e0312c678cb2f29cd72cc9c0f10 (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Not run: the delivery is not as expected (see Delivery).
Status    Check                                                        Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
NOT RUN   not_null:passenger_count                                            —          —         —
          passenger_count has no missing values
NOT RUN   between:fare_amount                                                 —          —         —
          fare_amount is at least 0. Rows missing fare_amount are
          skipped.

Run
  Run ID            75e1f854-5c1d-4009-895f-91a807911ec8
  Started at        2026-11-24T16:52:45+00:00
  Duration          5.76 s
  Runtime           polars
  Quollara version  0.1.0
```

The delivery is decided in steps, each after the one before passed. The file
was there and could be read, but its columns were not the agreed ones: in
January 2025 the TLC added `cbd_congestion_fee`, the new charge for driving
into Manhattan's congestion zone. The steps after the one that failed, and
every check, are `NOT RUN`, each saying what stopped it. The reason code,
`columns_mismatch`, names the kind of problem, so you can count such failures
across many runs. The later months keep the new column (February, June and
September 2025 all have it), so each fails the same way until your team
decides whether the column joins the agreed list.

A file that is not there yet fails the delivery the same way, at its first
step. [Checking the delivery](delivery.md) shows that, and the other ways a
delivery can be checked.

## Next

[How it fits together](concepts.md) explains the parts you just used, the
source, the suite, the rules, the runtime and the delivery, and the one this
page did not need: the record each run leaves behind.
