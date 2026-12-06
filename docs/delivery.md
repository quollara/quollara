# Delivery checks

<!-- live -->

A delivery declaration specifies what a batch must meet before row checks run.
It checks availability, readability, an optional expected schema and a minimum
row count. A missing month, an unreadable file and a changed column need
different responses. Each failed step gives the team a reason to take to the
feed owner.

Use a delivery to enforce a producer’s data contract. Compare recorded
observations and completed runs with your calendar to measure timeliness and
recovery. [Measure delivery SLOs](analysis.md) shows the queries.

## One file

Require the scheduled file to be present and readable.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

from pathlib import Path
import pyarrow as pa

path = Path("prices.csv")
path.write_text("id,price\n001,12.50\n", encoding="utf-8")
source = qa.sources.File(
    path,
    format=qa.formats.Csv(schema={"price": pa.float64()}),
)
rule = qa.rules.NotNull("price")


def check_prices(delivery: qa.Delivery) -> qa.RunResult:
    """Checks the prices file against one delivery declaration.

    Args:
        delivery: What the file must meet before its rows are checked.

    Returns:
        The run's result.
    """
    suite = qa.Suite(
        "prices",
        dataset=source,
        checks=[rule],
        delivery=delivery,
    )
    return qa.run(suite, runtime=PolarsRuntime())


result = check_prices(qa.Delivery(availability=qa.delivery.File()))
print(f"Delivery status:  {result.delivery.status.value}")
print(f"Check status:     {result.check(rule).status.value}")
```

```text
Delivery status:  passed
Check status:     passed
```

## Expected schema

Add the agreed column names, order and types.

```python
schema = qa.Schema([("id", pa.string()), ("price", pa.float64())])
result = check_prices(
    qa.Delivery(availability=qa.delivery.File(), expected_schema=schema)
)
print(f"Expected schema:  {result.delivery.expected_schema.status.value}")
```

```text
Expected schema:  passed
```

The format reader declares how to parse CSV text. The schema compares the
observed types. It can report invalid values in a declared column, including
values outside a source’s representable range. A type mismatch takes precedence
over an invalid-value mismatch for that column. Layout columns participate only
if the expected schema names them.

## Minimum row count

Require the expected volume for the selected delivery.

```python
result = check_prices(
    qa.Delivery(
        availability=qa.delivery.File(),
        expected_schema=schema,
        min_rows=2,
    )
)
print(f"Rows step reason:  {result.delivery.rows.reason}")
print(f"Check status:      {result.check(rule).status.value}")
print(f"Check stopped by:  {result.check(rule).stopped_by}")
```

```text
Rows step reason:  rows_too_few
Check status:      not_run
Check stopped by:  rows
```

The default minimum is one. A readable empty table can pass its row-count step
with `min_rows=0`. A table partition still needs at least one matching row to
pass availability. A suite's `where=` cannot accompany a delivery. Use the
partition adapter for selection.

## Which types to write

Build the monthly contract with the types exposed by the source.

```python
from datetime import date

import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

TLC = "https://d37ci6vzurychx.cloudfront.net/trip-data"
AGREED_COLUMNS = qa.Schema([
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
])
```

Declare one month's file as a delivery that must have those columns.

```python
def monthly_trips(month: date, schema: qa.Schema = AGREED_COLUMNS) -> qa.Suite:
    """Declares the checks of one month's trip file.

    Args:
        month: The first day of the month the file is for.
        schema: The columns and types the file must have.

    Returns:
        A suite whose delivery is that month's file.
    """
    return qa.Suite(
        "green_taxi_trips",
        dataset=qa.sources.File(f"{TLC}/green_tripdata_{month:%Y-%m}.parquet"),
        delivery=qa.Delivery(
            availability=qa.delivery.File(month=month),
            expected_schema=schema,
        ),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )
```

Run the suite on January 2024.

```python
january = qa.run(monthly_trips(date(2024, 1, 1)), runtime=PolarsRuntime())
print(f"Expected schema:  {january.delivery.expected_schema.status.value}")
print(f"Rows:             {january.row_count}")
```

```text
Expected schema:  passed
Rows:             56551
```

Parquet presents its stored Arrow types. An engine may map the same business
column to a wider integer or a different timestamp type. Use
`result.source.columns` after a completed read to inspect the observed schema.
Agree on the contract independently before checking a new month.

## A month whose columns changed

Compare the next January file with the earlier agreement.

```python
result = qa.run(monthly_trips(date(2025, 1, 1)), runtime=PolarsRuntime())
step = result.delivery.expected_schema
print(f"Run status:       {result.status.value}")
print(f"Expected schema:  {step.status.value}")
print(f"Reason:           {step.reason}")
print(f"Message:          {step.message}")
```

```text
Run status:       failed
Expected schema:  failed
Reason:           columns_mismatch
Message:          extra column cbd_congestion_fee
```

```python
open_to_new = qa.Schema(AGREED_COLUMNS.columns, extra="allow")
result = qa.run(
    monthly_trips(date(2025, 1, 1), open_to_new),
    runtime=PolarsRuntime(),
)
print(f"Run status:       {result.status.value}")
print(f"Delivery status:  {result.delivery.status.value}")
```

```text
Run status:       passed
Delivery status:  passed
```

By default the schema checks exact order and fails extra columns. Use
`order="any"` when order is immaterial. With exact order, the expected columns
must keep their relative order. Inspect individual differences in
`schema_mismatches`.

## A month that has not arrived

Look up the expected file before deciding what to do with the rows.

```python
missing = qa.Suite(
    "prices",
    dataset=qa.sources.File("next_month.csv"),
    checks=[rule],
    delivery=qa.Delivery(availability=qa.delivery.File()),
)
absent = qa.run(missing, runtime=PolarsRuntime())
print(f"Run status:           {absent.status.value}")
print(f"Availability reason:  {absent.delivery.availability.reason}")
print(f"Check stopped by:     {absent.check(rule).stopped_by}")
```

```text
Run status:           failed
Availability reason:  file_missing
Check stopped by:     availability
```

An explicit missing-file finding fails availability. A permission or network
error can stop the run before it decides a requirement. Use the recorded step,
reason and available source evidence when interpreting an HTTP lookup. A
malformed stored file can fail readability. An interrupted transfer can be a
run error. Without a delivery, a missing file is a read error and the checks
remain NOT_RUN.

## File write time

Compare the reported modification time with a timezone-aware cutoff.

```python
from datetime import UTC, datetime

for since in (
    datetime(2024, 3, 1, tzinfo=UTC),
    datetime(2024, 4, 1, tzinfo=UTC),
):
    suite = qa.Suite(
        "green_taxi_trips",
        dataset=qa.sources.File(f"{TLC}/green_tripdata_2024-01.parquet"),
        delivery=qa.Delivery(availability=qa.delivery.FileChangedSince(since)),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    print(f"Written since {since.date()}")
    print(f"  Run status:  {result.status.value}")
    print(f"  Message:     {result.delivery.availability.message}")
```

```text
Written since 2024-03-01
  Run status:  passed
  Message:     None
Written since 2024-04-01
  Run status:  failed
  Message:     last written 2024-03-21T15:35:45+00:00, before 2024-04-01T00:00:00+00:00
```

`FileChangedSince` requires a reported write time at or after the cutoff. Write
time describes storage metadata. Use a digest to compare content and a landing
receipt for an exact arrival time.

## A folder for each month

Select a delivery from dates in the member names.

```python
from urllib.request import urlretrieve

Path("trips").mkdir()
for month in ("2024-01", "2024-02"):
    name = f"green_tripdata_{month}.parquet"
    urlretrieve(f"{TLC}/{name}", Path("trips", name))

trips = qa.sources.Folder(
    "trips",
    format=qa.formats.Parquet(),
    layout=qa.layouts.Names("green_tripdata_{month:%Y-%m}.parquet"),
)
```

Declare one month's file in the folder as the delivery.

```python
def copied_trips(month: date) -> qa.Suite:
    """Declares the checks of one month's file in the local folder.

    Args:
        month: The month whose file must be in the folder.

    Returns:
        A suite whose delivery is the file the layout names for that month.
    """
    return qa.Suite(
        "green_taxi_trips",
        dataset=trips,
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(month=month),
            expected_schema=AGREED_COLUMNS,
        ),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )
```

Check a month that was downloaded and one that was not.

```python
for month in (date(2024, 2, 1), date(2024, 3, 1)):
    result = qa.run(copied_trips(month), runtime=PolarsRuntime())
    step = result.delivery.availability
    # The message names the full path; shown here from this folder.
    message = (step.message or "").replace(str(Path.cwd()), ".")
    print(month)
    print(f"  Run status:  {result.status.value}")
    print(f"  Rows:        {result.row_count}")
    print(f"  Reason:      {step.reason}")
    print(f"  Message:     {message or None}")
```

```text
2024-02-01
  Run status:  passed
  Rows:        53577
  Reason:      None
  Message:     None
2024-03-01
  Run status:  failed
  Rows:        None
  Reason:      file_missing
  Message:     no file ./trips/green_tripdata_2024-03.parquet
```

A layout derives typed columns from names. Folder lists the available directory
prefix, then copies the files that match the requested values. With a date in a
flat filename, it may list the whole directory. Use
[Folders](sources/folders.md) for Hive directories and basename patterns.

## Table partitions

Check one month of a growing table.

```python
import pyarrow.parquet as pq

loaded = []
for month in (date(2024, 1, 1), date(2024, 2, 1)):
    rows = pq.read_table(
        Path("trips", f"green_tripdata_{month:%Y-%m}.parquet")
    )
    loaded.append(
        rows.append_column("month", pa.array([month] * rows.num_rows))
    )
green_trips = qa.sources.InMemory(pa.concat_tables(loaded), name="green_trips")

for month in (date(2024, 2, 1), date(2024, 3, 1)):
    suite = qa.Suite(
        "green_taxi_trips",
        dataset=green_trips,
        delivery=qa.Delivery(
            availability=qa.delivery.TablePartition(month=month)
        ),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    print(month)
    print(f"  Run status:  {result.status.value}")
    print(f"  Rows:        {result.row_count}")
    print(f"  Message:     {result.delivery.availability.message}")
```

```text
2024-02-01
  Run status:  passed
  Rows:        53577
  Message:     None
2024-03-01
  Run status:  failed
  Rows:        0
  Message:     no rows where month is 2024-03-01
```

`TablePartition` applies to an in-memory table, a Spark DataFrame or a
compatible engine table. Its availability depends on the selected rows. For an
existing warehouse table, use its source and runtime with the same declaration.

<!-- skip: requires an existing PostgreSQL table with a date column named month -->
```python
from quollara.runtimes.postgres import PostgreSQLRuntime

source = qa.sources.PostgreSQL().table("green_trips", schema="public")
suite = qa.Suite(
    "green_trips",
    dataset=source,
    checks=[qa.rules.NotNull("fare_amount")],
    delivery=qa.Delivery(
        availability=qa.delivery.TablePartition(month=date(2024, 2, 1))
    ),
)
result = qa.run(suite, runtime=PostgreSQLRuntime())
```

## Availability adapters

| Adapter | Source | Requirement |
| --- | --- | --- |
| `File` | `File` | Find the declared file |
| `FileChangedSince` | `File` | Meet the reported write-time cutoff |
| `Folder` | `Folder` | Find files matching the source declaration |
| `FilePartition` | `Folder` with a layout | Find files matching the named layout values |
| `Table` | Table source, frame or in-memory table | Find the table |
| `TablePartition` | Table source, frame or in-memory table | Find at least one row with the named values |

A delivery has three steps by default and four with an expected schema. A
failed step stops subsequent steps and all row checks. Those outcomes are
NOT_RUN and identify what stopped them. An operational error can leave a step
undecided. [Reason codes](reasons.md) lists the reason each failed step gives.

## What arrived

Use a consistent named date parameter for each suite's calendar. Reruns for the
same date share the delivery key and each attempt has its own run ID. The key
writes each value as `name=value`, sorted by name and joined by `/`. Text is
quoted, so `n=1` and `n="1"` are different deliveries:
`day=2026-11-12/region="eu"`. The delivery version identifies the declaration
independently of the occasion. A partition of a table has no partition-specific
write time or data version. For a whole source, interpret the data version with
its fingerprint kind and coverage.

```python
february = qa.run(
    qa.Suite(
        "green_taxi_trips",
        dataset=green_trips,
        delivery=qa.Delivery(
            availability=qa.delivery.TablePartition(month=date(2024, 2, 1))
        ),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    ),
    runtime=PolarsRuntime(),
)
for run in (january, february):
    arrived = run.delivery
    print(f"Delivery key:    {arrived.key}")
    print(f"  Rows:          {arrived.observed_rows}")
    print(f"  Written at:    {arrived.written_at}")
    print(f"  Data version:  {arrived.data_version}")
```

```text
Delivery key:    month=2024-01-01
  Rows:          56551
  Written at:    2024-03-21 15:35:45+00:00
  Data version:  sha256:1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad
Delivery key:    month=2024-02-01
  Rows:          53577
  Written at:    None
  Data version:  None
```

## The record of a delivery

The run header keeps delivery parameters and their types, key, version,
observation time, write time when known and observed rows. The record also
includes the declaration, step outcomes and schema mismatches. File entries can
retain lookup metadata when reading fails. Read [Run records](records.md) and
[Record tables](record-tables.md) for persistence and joins.
