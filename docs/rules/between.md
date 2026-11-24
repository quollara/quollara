# Between

<!-- live -->

`Between(column, low=, high=)` checks that a column's values lie within
bounds. Either bound may be left out, for a one-sided check, and both are
included unless you say otherwise.

## Example

The green taxi trips of January 2024, which New York City's Taxi and
Limousine Commission (TLC) publishes, the data of
[your first real run](../getting-started.md). No fare should be negative,
and the team expects from one to six passengers on a trip:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
fare = qa.rules.Between("fare_amount", 0, None)
passengers = qa.rules.Between("passenger_count", 1, 6)
suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[fare, passengers])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
green_taxi_trips: FAILED

Summary
  Checks            0 passed, 0 warned, 2 failed, 0 errors (2 checks)
  Rows read         56551
  Suite version     5f2aa32decb5

Data
  Dataset           green_tripdata_2024-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Source kind       file
  Data as of        2026-11-24T20:03:12+00:00
  Modified at       2024-03-21T15:35:45+00:00
  Fingerprint       sha256 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   between:fare_amount                                             99.68%       100%       182
         fare_amount is at least 0. Rows missing fare_amount are
         skipped.
         182 of 56551 values are below 0; values range from -70.0 to
         1422.6
FAILED   between:passenger_count                                         99.03%       100%       515
         passenger_count is between 1 and 6. Rows missing
         passenger_count are skipped.
         515 of 53136 values are outside [1, 6]; values range from 0
         to 9
         3415 rows skipped: passenger_count is missing

Run
  Run ID            a201fdee-a8f2-4603-9a05-7bfd0ab9bb0f
  Started at        2026-11-24T20:03:11+00:00
  Duration          0.89 s
  Runtime           polars
  Quollara version  0.1.0
```

182 fares are below 0, and the report says what range the fares take: from
-70 to 1,422.60. 515 trips record no passengers, or more than six. The
passenger count of 3,415 trips is missing, so they are skipped, and the
report says so.

## Bounds

`low` and `high` are included by default. `include_low=False` or
`include_high=False` leaves an end out, so a range of days can include its
first day and exclude its last:

```python
from datetime import date

year = qa.rules.Between("day", date(2025, 1, 1), date(2026, 1, 1), include_high=False)
print(year.describe())
```

```text
day is at least 2025-01-01 and less than 2026-01-01. Rows missing day are skipped.
```

Values are compared as they are stored, with no tolerance. A bound is read as
a value of the column's type, so `1` means the decimal `1` for a decimal
column, and a bound that type cannot hold exactly is an `ERROR`, as
[numbers in checks](../checks.md#numbers-in-checks) explains. A range that
holds no value, such as a low bound above the high one, is refused when the
rule is made.

A column read as text cannot be compared with numbers: the check is an `ERROR`
that names the column and its type. Declare the column's type, such as
`schema={"quantity": pa.int64()}` for a [file](../sources/files.md).

## Missing values

A row where the column is missing is skipped, and reported. The share that
passed covers only the values present, so in the example the passenger check
judged the 53,136 trips that have a count. To require a value, add
[`NotNull`](not-null.md).

## Options

`mostly=` tolerates a share of values out of range, and `where=` limits the
check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose value is out of range. Here are the
first three negative fares, with when each trip started and its total:

```python
failures = qa.FailingRows(limit=3)
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(fare).to_pylist():
    print(row["lpep_pickup_datetime"], row["fare_amount"], row["total_amount"])
```

```text
2024-01-01 07:54:11 -7.2 -8.7
2024-01-01 08:56:36 -3.7 -5.2
2024-01-01 19:19:50 -3.0 -4.5
```

To compare one column with another, such as a shipping date after the order
date, use [`ColumnsAscending`](columns-ascending.md).
