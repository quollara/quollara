# Runtimes

<!-- live -->

A runtime is the engine that computes a suite's checks. `PolarsRuntime`
computes them in your Python process; an engine runtime, such as
`SnowflakeRuntime`, computes them in the warehouse that holds the data, so
the rows do not leave it. Give the runtime to `qa.run` as `runtime=`.

The suite says what to check; the runtime decides only where the work runs.
Every runtime computes the same checks with the same meaning. So you can
write the checks once, run them where the data lives, and move them to
another engine without changing them. A check that an engine cannot compute
as defined reports `error` instead of a different answer. A mean can
differ within the accuracy bound that [Testing
checks](../testing.md#types-and-invalid-rows) describes.

## Write the checks once

This function declares the checks of the New York green taxi trips for any
source. The examples below run it on the public file with Polars, and on the
same month loaded into Snowflake.

## Reusable checks

Build each suite with the source for its runtime.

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
    """Declares the same checks of the taxi trips for any source.

    Args:
        dataset: Where the trips are: the public file, or the warehouse table.

    Returns:
        A suite with the same checks, whichever source it reads.
    """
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

## Run them in Python

`PolarsRuntime` reads the public Parquet file into your process and computes
the checks there.

```python
trips_file = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
on_polars = qa.run(trips_suite(trips_file), runtime=PolarsRuntime())
for check in on_polars.checks:
    print(check.check_id)
    print(f"  Status:   {check.status.value}")
    print(f"  Failing:  {check.failing}")
```

```text
not_null:passenger_count
  Status:   failed
  Failing:  3415
between:fare_amount
  Status:   failed
  Failing:  182
between:passenger_count
  Status:   failed
  Failing:  515
dropoff_after_pickup
  Status:   passed
  Failing:  0
charges_add_up
  Status:   failed
  Failing:  7121
one_record_per_trip
  Status:   failed
  Failing:  362
```

## Run them in a warehouse

`SnowflakeRuntime` computes the same checks inside Snowflake, on the same
month loaded into a table named `GREEN_TRIPS`. It was loaded with this SQL,
which takes the columns and their types from the file:

```sql
CREATE FILE FORMAT TRIPS_PARQUET TYPE = PARQUET USE_LOGICAL_TYPE = TRUE;
CREATE STAGE TRIPS_STAGE FILE_FORMAT = TRIPS_PARQUET;
PUT 'file:///data/green_tripdata_2024-01.parquet' @TRIPS_STAGE AUTO_COMPRESS = FALSE;
CREATE TABLE GREEN_TRIPS USING TEMPLATE (
  SELECT ARRAY_AGG(OBJECT_CONSTRUCT(*)) WITHIN GROUP (ORDER BY ORDER_ID)
  FROM TABLE(INFER_SCHEMA(LOCATION => '@TRIPS_STAGE', FILE_FORMAT => 'TRIPS_PARQUET'))
);
COPY INTO GREEN_TRIPS FROM @TRIPS_STAGE
  FILE_FORMAT = (FORMAT_NAME = 'TRIPS_PARQUET')
  MATCH_BY_COLUMN_NAME = CASE_SENSITIVE;
```

The run uses a named connection, `analytics`. [Snowflake](../sources/snowflake.md)
explains how to connect, and the access the role needs.

<!-- skip: needs a Snowflake account -->
```python
from quollara.runtimes.snowflake import SnowflakeRuntime

trips_table = qa.sources.Snowflake("analytics").table("GREEN_TRIPS")
on_snowflake = qa.run(trips_suite(trips_table), runtime=SnowflakeRuntime())
for polars, snowflake in zip(on_polars.checks, on_snowflake.checks):
    print(polars.check_id)
    print(f"  Failing on Polars:     {polars.failing}")
    print(f"  Failing in Snowflake:  {snowflake.failing}")
```

```text
not_null:passenger_count
  Failing on Polars:     3415
  Failing in Snowflake:  3415
between:fare_amount
  Failing on Polars:     182
  Failing in Snowflake:  182
between:passenger_count
  Failing on Polars:     515
  Failing in Snowflake:  515
dropoff_after_pickup
  Failing on Polars:     0
  Failing in Snowflake:  0
charges_add_up
  Failing on Polars:     7121
  Failing in Snowflake:  7121
one_record_per_trip
  Failing on Polars:     362
  Failing in Snowflake:  362
```

Every check finds the same failing rows on both engines.

## Compare what each run read

The report of each run says what it read and how. Read it before you
compare the outcomes of two runs.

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
  Data as of        2026-12-07T00:43:08+00:00
  Read completed    2026-12-07T00:43:09+00:00
  Modified at       2026-12-07T00:40:13+00:00
  Fingerprint       unavailable
  Consistency       time travel
  Engine version    10.43.102
  Source statement  01c8e66b-020a-4f55-0000-0013d0de7045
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
  Run ID            6882f5a8-1be1-43d7-ae00-0cb8ef79e32e
  Started at        2026-12-07T00:43:06+00:00
  Duration          4.21 s
  Runtime           snowflake
  Quollara version  0.1.0
```

The Polars run read a copy of the file and identifies it by its SHA-256. The
Snowflake run read the table at one point in time with Time Travel, and
identifies that read by its statement ID. See [How a run holds its
read](held-read.md).

Column types can differ between two sources of the same data: the file has
`int32` vendor IDs, and the table has `NUMBER(38,0)`. The checks above accept
both. An expected schema of a delivery may need different types on each
source.

## Choose a runtime

Use `PolarsRuntime` for data in memory, files, folders and CKAN. For a table
in an engine, use the runtime of that engine, such as `BigQueryRuntime` for
`qa.sources.BigQuery`. [Sources](../sources/README.md) lists every source with
its runtime and setup.

## Find the engine's jobs of a run

An engine runtime records the jobs it ran in `result.engine_jobs` and in the
run record, by step and job ID. Use them to find the run in the engine's own
history, for example to see what it cost. The entries are kept even when a
later step of the run fails.

| Runtime | `job_id` | The run's ID on the engine's side |
| --- | --- | --- |
| BigQuery | each query job's ID | each job's label `quollara_run_id`, beside `application: quollara`, so `INFORMATION_SCHEMA.JOBS` finds a run's jobs and their cost |
| Trino | each query's ID | none, since the connection is yours: set `client_tags` on it |
| Spark | each job's ID, in the application named in `source_details` | the job tag `quollara-run-<run_id>`, added beside your own tags and job group while the run works |
| Snowflake | each query's ID, as `QUERY_HISTORY` shows it | none, since the connection is yours: set `QUERY_TAG` on it |
| SQL Server | none, since the driver gives no query ID | none |
| PostgreSQL, MySQL | none | none |
| Polars | none, since it runs in your process | none |
