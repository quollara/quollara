# Runtimes

<!-- live -->

A runtime holds a compatible source and computes the measures requested by the checks.
It uses the held input for delivery decisions, row checks and any requested samples, then cleans up.

During a migration, compare check IDs, versions, counts and required values on matched inputs.
Start with the [four orders in memory](../README.md#quick-start). The comparison below uses a January 2024 TLC file and a previously loaded Snowflake table.
The outputs come from the original comparison.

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

## Polars

Read the public Parquet file in the Python process.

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

## Snowflake

Identify the preloaded GREEN_TRIPS table with the original column names and matching month.

The original load used the following SQL. The column declaration is abbreviated. These statements describe the preparation for the captured run.

```sql
CREATE TABLE GREEN_TRIPS ("VendorID" NUMBER(10,0), "lpep_pickup_datetime" TIMESTAMP_NTZ(6), ...);
PUT 'file:///data/green_tripdata_2024-01.parquet' @%GREEN_TRIPS;
COPY INTO GREEN_TRIPS FROM @%GREEN_TRIPS
  FILE_FORMAT = (TYPE = PARQUET USE_LOGICAL_TYPE = TRUE)
  MATCH_BY_COLUMN_NAME = CASE_SENSITIVE;
```

The original session used the named connection `quollara`. [Snowflake](sources/snowflake.md) explains access and retention requirements.

<!-- skip: needs a Snowflake account -->
```python
from quollara.runtimes.snowflake import SnowflakeRuntime

trips_table = qa.sources.Snowflake("quollara").table("GREEN_TRIPS")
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

## Read evidence

Inspect the source and run details before comparing outcomes.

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

The file digest identifies copied bytes. Snowflake identifies its held read by a statement. Column widths can differ across the two sources.
The checks shown accept the mapped types. A delivery schema may need different types on each source.

## Runtime selection

Use Polars for in-memory data, files, folders and CKAN. Use the matching runtime for an engine source.
The [source lookup](sources/README.md) lists every source/runtime pair and its setup.
If an engine cannot compute a requirement as defined, its check reports ERROR. A mean permits the [documented accuracy bound](testing.md).
Use recorded engine jobs and service usage to investigate a particular workload.
