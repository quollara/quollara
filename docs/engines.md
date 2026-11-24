# Running on another engine

<!-- live -->

A suite says what must be true of the data. A runtime says what computes
it. The same suite runs with Polars in your Python process, or inside
BigQuery, Snowflake, SQL Server, PostgreSQL, MySQL, Trino or Spark, where
the data already is: only the results come back. Quollara defines what every
check computes, including missing values, floating-point rounding and dates,
and tests every engine against that definition, so a check gives the same
answer wherever it runs. When an engine cannot compute a check exactly, the
check is an `ERROR` that says so, never a different answer.

This page runs one suite twice on the same rows: the green taxi trips of
January 2024 that New York City's Taxi and Limousine Commission (TLC)
publishes, the data of [your first real run](getting-started.md). First with
Polars, on the TLC's Parquet file; then inside Snowflake, on a table that
holds the same rows.

## One suite, any dataset

The suite is made by a function, so the same checks can be given any
dataset:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

CHARGES = [
    "fare_amount",
    "extra",
    "mta_tax",
    "tip_amount",
    "tolls_amount",
    "improvement_surcharge",
    "congestion_surcharge",
]
TRIP = [
    "VendorID",
    "lpep_pickup_datetime",
    "lpep_dropoff_datetime",
    "PULocationID",
    "DOLocationID",
]


def trips_suite(dataset) -> qa.Suite:
    return qa.Suite(
        "green_taxi_trips",
        dataset=dataset,
        checks=[
            qa.rules.NotNull("passenger_count"),
            qa.rules.Between("fare_amount", 0, None),
            qa.rules.Between("passenger_count", 1, 6),
            qa.rules.ColumnsAscending(
                ["lpep_pickup_datetime", "lpep_dropoff_datetime"],
                name="dropoff_after_pickup",
            ),
            qa.rules.SumEquals(CHARGES, "total_amount", name="charges_add_up"),
            qa.rules.Unique(TRIP, name="one_record_per_trip"),
        ],
    )
```

## With Polars

`PolarsRuntime()` reads the file into your Python process and computes every
check there:

```python
trips_file = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
on_polars = qa.run(trips_suite(trips_file), runtime=PolarsRuntime())
for check in on_polars.checks:
    print(check.check_id, check.status, check.failing)
```

```text
not_null:passenger_count failed 3415
between:fare_amount failed 182
between:passenger_count failed 515
dropoff_after_pickup passed 0
charges_add_up failed 7121
one_record_per_trip failed 362
```

## Inside Snowflake

Say the team loads each month into a Snowflake table, `GREEN_TRIPS`, with the
file's twenty columns. Here it was made with the column names of the file, in
quotes so that Snowflake keeps their case, and loaded from the file with
`COPY INTO`:

```sql
CREATE TABLE GREEN_TRIPS ("VendorID" NUMBER(10,0), "lpep_pickup_datetime" TIMESTAMP_NTZ(6), ...);
PUT 'file:///data/green_tripdata_2024-01.parquet' @%GREEN_TRIPS;
COPY INTO GREEN_TRIPS FROM @%GREEN_TRIPS
  FILE_FORMAT = (TYPE = PARQUET USE_LOGICAL_TYPE = TRUE)
  MATCH_BY_COLUMN_NAME = CASE_SENSITIVE;
```

`qa.sources.Snowflake("quollara")` connects with the connection named
`quollara` in `~/.snowflake/connections.toml`, as Snowflake's own tools do;
[Snowflake tables](sources/snowflake.md) explains the settings, and needs
`pip install "quollara[snowflake]"`. `SnowflakeRuntime()` computes every check
inside Snowflake, in a handful of queries, and only the counts come back. The
suite is the same:

<!-- skip: needs a Snowflake account -->
```python
from quollara.runtimes.snowflake import SnowflakeRuntime

trips_table = qa.sources.Snowflake("quollara").table("GREEN_TRIPS")
on_snowflake = qa.run(trips_suite(trips_table), runtime=SnowflakeRuntime())
for polars, snowflake in zip(on_polars.checks, on_snowflake.checks):
    print(
        polars.check_id, polars.failing, "on Polars,", snowflake.failing, "in Snowflake"
    )
```

```text
not_null:passenger_count 3415 on Polars, 3415 in Snowflake
between:fare_amount 182 on Polars, 182 in Snowflake
between:passenger_count 515 on Polars, 515 in Snowflake
dropoff_after_pickup 0 on Polars, 0 in Snowflake
charges_add_up 7121 on Polars, 7121 in Snowflake
one_record_per_trip 362 on Polars, 362 in Snowflake
```

Every check gives the same answer on both, down to the trips whose charges,
as floating-point numbers, do not add up to their total. A sum of floats can
differ in its last digit from one engine to another, so Quollara compares
floats up to that rounding, the same way on every engine, as
[conditions](conditions.md#numbers) explains.

## What each run records

Each run records how it read the data. The run on Polars read a copy of the
file, and records the file's SHA-256 fingerprint. The run in Snowflake read
the table as it was at one moment, by Snowflake's time travel, and records
the statement that pinned that moment, so its queries all saw the same rows
while other sessions loaded more:

<!-- skip: needs a Snowflake account -->
```python
qa.report.show(on_snowflake)
```

```text
green_taxi_trips: FAILED

Summary
  Checks            1 passed, 0 warned, 5 failed, 0 errors (6 checks)
  Rows read         56551
  Suite version     945a5359d665

Data
  Dataset           GREEN_TRIPS
  Source            snowflake://QUOLLARA_TEST/CHECKS/GREEN_TRIPS
  Source kind       table
  Data as of        2026-11-24T20:54:55+00:00
  Fingerprint       unavailable
  Consistency       time travel
  Engine version    10.42.104
  Source statement  01c8a206-010a-19fa-0012-6512001bc23a
  Source ordering   run-local arbitrary order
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
FAILED   between:passenger_count                                         99.03%       100%       515
         passenger_count is between 1 and 6. Rows missing
         passenger_count are skipped.
         515 of 53136 values are outside [1, 6]; values range from 0
         to 9
         3415 rows skipped: passenger_count is missing
PASSED   dropoff_after_pickup                                              100%       100%         0
         lpep_pickup_datetime ≤ lpep_dropoff_datetime, where both
         are present. Rows with fewer than two present values are
         skipped.
FAILED   charges_add_up                                                   86.6%       100%      7121
         fare_amount + extra + mta_tax + tip_amount + tolls_amount +
         improvement_surcharge + congestion_surcharge =
         total_amount. Rows missing any of these values are skipped.
         7121 of 53136 rows do not add up
         3415 rows skipped: congestion_surcharge is missing
FAILED   one_record_per_trip                                             99.36%       100%       362
         the combination of VendorID, lpep_pickup_datetime,
         lpep_dropoff_datetime, PULocationID and DOLocationID is
         unique. Rows missing any of these values are skipped.
         362 of 56551 rows have a duplicate

Run
  Run ID            2d51a77a-5fb9-40bb-8bc4-491b8265baa6
  Started at        2026-11-24T20:54:52+00:00
  Duration          4.3 s
  Runtime           snowflake
  Quollara version  0.1.0
```

The two runs differ in what they read, so their records do too: the source,
its kind and how it was held. The checks, their versions and their results
are the same, so the two records can be compared check by check, as a team
moving a table from one engine to another would.

## What changes from one engine to another

The checks do not change, but three things can.

Each engine has its own column types, and each source translates them.
Snowflake keeps every whole number as `NUMBER`, so `VendorID`, an `int32` in
the file, is an `int64` in Snowflake. A check does not mind, but an expected
schema written for one engine does, as
[which types to write](delivery.md#which-types-to-write) explains.

An engine that cannot compute a check exactly makes that check an `ERROR`
that says why, and the other checks run. SQL Server 2019 and 2022 have no
regular expressions, for example, so `Matches` is an `ERROR` there. Each
[source's page](sources/README.md) says what its engine cannot do.

The cost of a run differs too. Polars reads the whole file into your
process. A warehouse computes where the data is and bills for it, as each
source's page explains: Snowflake for its warehouse's time, BigQuery for the
bytes a query reads.
