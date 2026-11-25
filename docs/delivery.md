# Checking the delivery

<!-- live -->

A check on rows judges the rows it is given. When a month's file never
arrives, or arrives with only a header, there are no rows to judge, and every
check passes with nothing to check. When a file arrives with its columns
renamed or dropped, the checks fail one by one, or are errors, and none of
them says what really happened: the file is not what was agreed.

A suite with a `delivery=` decides the delivery itself before any check
runs: whether it is there, whether it can be read, whether it has the agreed
columns, and whether it holds enough rows. Only a delivery that is as agreed
has its rows checked. If it is not, the run fails, says which step failed and
why, and no check runs.

This page uses the same data as [your first real run](getting-started.md):
the green taxi trips that New York City's Taxi and Limousine Commission (TLC)
publishes, one Parquet file a month, about two months after the month ends.
A team that loads them every month has agreed on the twenty columns January
2024 has.

## A month that arrived as agreed

The suite is built for one month, because the file's name holds the month.
`qa.delivery.File(month=month)` says the file must be there, and names the
delivery by the month it is for. `qa.Schema` lists the agreed columns, in
order, with their types. The one check stands for the checks your team runs
on the rows; [your first real run](getting-started.md) has more.

```python
from datetime import date

import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

TLC = "https://d37ci6vzurychx.cloudfront.net/trip-data"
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


def monthly_trips(month: date, schema: qa.Schema = AGREED_COLUMNS) -> qa.Suite:
    return qa.Suite(
        "green_taxi_trips",
        dataset=qa.sources.File(f"{TLC}/green_tripdata_{month:%Y-%m}.parquet"),
        delivery=qa.Delivery(
            availability=qa.delivery.File(month=month), expected_schema=schema
        ),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )


january = qa.run(monthly_trips(date(2024, 1, 1)), runtime=PolarsRuntime())
qa.report.show(january)
```

```text
green_taxi_trips: PASSED

Summary
  Checks            1 passed, 0 warned, 0 failed, 0 errors (1 check)
  Delivery          PASSED
  Rows read         56551
  Suite version     40115b64b70e

Delivery
  Key               month=2024-01-01
  Expected          green_tripdata_2024-01.parquet is there
  Looked at         2026-11-25T03:00:14+00:00
  Availability      PASSED
  File              https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Size              1362284 bytes
  Modified at       2024-03-21T15:35:45+00:00
  SHA-256           1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad
  Readable          PASSED
  Expected schema   PASSED
  Rows              PASSED
  Rows held         56551
  Rows expected     at least 1
  Delivery version  1f4d48f6fe6f

Data
  Dataset           green_tripdata_2024-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Source kind       file
  Data as of        2026-11-25T03:00:15+00:00
  Modified at       2024-03-21T15:35:45+00:00
  Fingerprint       sha256 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Status   Check                                        Observed   Required   Failing
───────────────────────────────────────────────────────────────────────────────────
PASSED   not_null:lpep_pickup_datetime                    100%       100%         0
         lpep_pickup_datetime has no missing values

Run
  Run ID            26369ced-ad8b-4a23-9bb8-d41211111175
  Started at        2026-11-25T03:00:14+00:00
  Duration          1.19 s
  Runtime           polars
  Quollara version  0.1.0
```

The Delivery section says what was expected, when the run looked, and how
each step went. It also says which file the run found: its address, its
size, when the TLC last wrote it, and a SHA-256 fingerprint of its bytes, so
a later run can tell whether the same file was checked again.

## What is decided, in order

A delivery is decided in four steps, each after the one before passed:

1. **Availability.** The delivery's `availability` adapter decides whether it
   is there. A file is looked for without reading it, so a file that is not
   there is never downloaded.
2. **Readable.** The delivery is read. A file that is cut short, a CSV row
   with too few fields, or a file that is not valid Parquet fails here, with
   the reason.
3. **Expected schema.** If the delivery has an `expected_schema`, its columns
   are compared with it, and every difference is named at once.
4. **Rows.** It holds at least `min_rows` rows. The default is 1, so an empty
   delivery fails; `min_rows=0` allows one.

A step that fails is a finding about the delivery, so the run is `FAILED`.
The step says why in words, and as a reason code, such as `file_missing` or
`columns_mismatch`, with the facts in its `details`;
[reason codes](reasons.md) lists them all. The steps after it, and every
check, are `NOT_RUN`, and each says what stopped it. A run that could not
look at all, because it was not allowed to or the network failed, is
`ERROR`, as any run that could not read its data is: it says nothing about
the delivery.

## A month whose columns changed

From January 2025, the TLC's files have a twenty-first column,
`cbd_congestion_fee`, for the congestion pricing that started in Manhattan
that month. For the team, that is a change to what was agreed, and the
schema step says so:

```python
result = qa.run(monthly_trips(date(2025, 1, 1)), runtime=PolarsRuntime())
step = result.delivery.expected_schema
print(result.status, step.status, step.reason)
print(step.message)
```

```text
failed failed columns_mismatch
extra column cbd_congestion_fee
```

[Your first real run](getting-started.md#check-that-each-month-arrived-as-agreed)
shows this run's full report. Once the team has agreed to the new column, it
adds it to the expected schema. A team that accepts new columns as they come
allows them with `extra="allow"` instead, and the same month passes:

```python
open_to_new = qa.Schema(AGREED_COLUMNS.columns, extra="allow")
result = qa.run(monthly_trips(date(2025, 1, 1), open_to_new), runtime=PolarsRuntime())
print(result.status, result.delivery.status)
```

```text
passed passed
```

## The expected columns

`qa.Schema` lists the columns a delivery is expected to have, in order, with
their types. Names are exact. Types are compared by what they hold, not by
how they are stored. The size of a number, a decimal's precision and scale,
and a timestamp's time zone count, so `int32` and `int64` differ. How the
values are stored does not count, so `string` and `large_string` are the same,
and so are timestamps in milliseconds and in microseconds. By default the
columns must be in this order, and no other column may be there;
`order="any"` and `extra="allow"` relax that.

### Which types to write

The types in a `qa.Schema` are [Arrow](https://arrow.apache.org/) types,
written with `pyarrow`, such as `pa.int64()` or `pa.timestamp("us")`. Arrow
is how Quollara names column types, whatever the source. A Parquet file
stores Arrow types already, so its columns have the types the file says.
Other sources translate their own types. A database table's types come
from its catalog, so an empty table keeps them. In PostgreSQL, `integer` is
`int32`, `bigint` is `int64`, and `timestamp with time zone` is
`timestamp("us", "UTC")`. In BigQuery, `INT64` is `int64`, `TIMESTAMP` is
`timestamp("us", "UTC")`, and `DATETIME` is `timestamp("us")`. A JSON column
is `pa.json_()`, which is not text: `pa.string()` does not match it. Each
[source's page](sources/README.md) lists the types it reads exactly. A
column of a type Quollara
[cannot read](sources/README.md#columns-quollara-cannot-read) matches no
type, so the schema step says so rather than pass it.

So an expected schema describes one source, as Quollara reads it, and the
same agreed columns can have other types on another engine. A SQL Server
`int` is `int32`; moved to BigQuery as `INT64`, the same column is `int64`.
The expected schema written for SQL Server reports the difference on
BigQuery as `quantity is int64, not int32`, because the column did get wider.

You do not have to work the types out by hand. Every run records the columns
it read, with their types, in `result.source.columns`, whether or not the
suite has a delivery. Run once, then write down what it read. Here are the
columns of January 2024:

```python
for column in january.source.columns:
    print(column.column_name, column.data_type)
```

```text
VendorID int32
lpep_pickup_datetime timestamp[us]
lpep_dropoff_datetime timestamp[us]
store_and_fwd_flag large_string
RatecodeID int64
PULocationID int32
DOLocationID int32
passenger_count int64
trip_distance double
fare_amount double
extra double
mta_tax double
tip_amount double
tolls_amount double
ehail_fee double
improvement_surcharge double
total_amount double
payment_type int64
trip_type int64
congestion_surcharge double
```

The types are printed with Arrow's names. Most are the names you write, as
in `int64` and `pa.int64()`, but a few are not: `double` is `pa.float64()`,
`float` is `pa.float32()`, and `timestamp[us, tz=UTC]` is
`pa.timestamp("us", "UTC")`. `large_string` is how this file stores text, and
`pa.string()` matches it, as in `AGREED_COLUMNS`.

### The schema never changes what is read

The expected schema only checks: it never changes how the delivery is read,
so the checks see the same columns with or without it. A CSV file has no
types of its own, and its columns are text unless its format declares their
types. A column expected as a number and read as text is a difference, such
as `LocationID is string, not int32`, and a value that cannot be read as its
declared type also fails the schema. Here a file of taxi zones, declared to
have whole-number IDs, has one ID that is not a number, and its columns in
another order than expected:

```python
from pathlib import Path

Path("taxi_zones.csv").write_text(
    "LocationID,Borough,Zone\n"
    "1,EWR,Newark Airport\n"
    "2,Queens,Jamaica Bay\n"
    "N/A,Unknown,\n"
)
zones = qa.Suite(
    "taxi_zones",
    dataset=qa.sources.File(
        "taxi_zones.csv", format=qa.formats.Csv(schema={"LocationID": pa.int32()})
    ),
    delivery=qa.Delivery(
        availability=qa.delivery.File(),
        expected_schema=qa.Schema(
            [
                ("LocationID", pa.int32()),
                ("Zone", pa.string()),
                ("Borough", pa.string()),
            ]
        ),
    ),
    checks=[qa.rules.NotNull("LocationID")],
)
result = qa.run(zones, runtime=PolarsRuntime())
print(result.delivery.expected_schema.message)
```

```text
LocationID: 1 of 3 values is not a valid int32; columns in the order LocationID, Borough, Zone, not LocationID, Zone, Borough
```

## A month that has not arrived

Quollara keeps no calendar and no deadlines. The scheduler that starts the
run, such as cron or Airflow, decides when a month is due, and the run looks
when it is started and records when it looked. A month that arrives late
shows as a failed run followed by a passing one for the same month.

Asking the TLC for a month it has not published yet does not say the file
is missing, though. Its server answers `403 Forbidden`, as many object
stores do when a file is not there and listing is not allowed, so Quollara
cannot tell a missing file from one it may not read. Rather than guess, the
run is an `ERROR`, saying the read was refused:

```python
result = qa.run(monthly_trips(date(2027, 1, 1)), runtime=PolarsRuntime())
print(result.status, result.delivery.availability.status)
print(result.error.type, result.error.message)
```

```text
error not_run
permission_denied Could not read dataset 'green_tripdata_2027-01.parquet': https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2027-01.parquet: HTTP 403 Forbidden. Grant access and run again. No check ran.
```

Where a place can say that a file is not there, the delivery fails, with the
reason `file_missing`. A local folder, a bucket the run may list, or a
server that answers `404 Not Found` can.

## A folder for each month

Many teams copy each month's file into a folder of their own, keeping the
TLC's names. A [folder source](sources/folders.md) reads such a folder, and
its layout turns a part of each file's name into a column: here
`qa.layouts.Names` reads the month from `green_tripdata_2024-02.parquet`.
`FilePartition` then finds one month's file, and the run lists and reads
only that file. This copies two months, about three megabytes:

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


def copied_trips(month: date) -> qa.Suite:
    return qa.Suite(
        "green_taxi_trips",
        dataset=trips,
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(month=month),
            expected_schema=AGREED_COLUMNS,
        ),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )


for month in (date(2024, 2, 1), date(2024, 3, 1)):
    result = qa.run(copied_trips(month), runtime=PolarsRuntime())
    step = result.delivery.availability
    # The message names the full path; shown here from this folder.
    message = (step.message or "").replace(str(Path.cwd()), ".")
    print(month, result.status, result.row_count, step.reason, message)
```

```text
2024-02-01 passed 53577 None
2024-03-01 failed None file_missing no file ./trips/green_tripdata_2024-03.parquet
```

March was never copied, so its run fails with `file_missing`, naming the
file it looked for. The layout's `month` column is not one of the file's own
columns, so the expected schema need not list it. The same suite reads a
folder in object storage, such as `s3://lake/raw/green_trips/`: only the
folder's location changes. A folder per month, such as
`green_trips/month=2024-02/`, works the same way with `qa.layouts.Hive`.

## A file replaced in place

Some deliveries replace the same file each time. `FileChangedSince` is there
when the file was last written at or after a time the scheduler gives, by
the time the file's place keeps; for a file over HTTPS, the server's
`Last-Modified`. The TLC last wrote January 2024 on 21 March 2024:

```python
from datetime import UTC, datetime

for since in (datetime(2024, 3, 1, tzinfo=UTC), datetime(2024, 4, 1, tzinfo=UTC)):
    suite = qa.Suite(
        "green_taxi_trips",
        dataset=qa.sources.File(f"{TLC}/green_tripdata_2024-01.parquet"),
        delivery=qa.Delivery(availability=qa.delivery.FileChangedSince(since)),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    print(since.date(), result.status, result.delivery.availability.message)
```

```text
2024-03-01 passed None
2024-04-01 failed last written 2024-03-21T15:35:45+00:00, before 2024-04-01T00:00:00+00:00
```

A newer time shows that the file was written, not that its content changed:
copying the same file again gives it a new time too. Each run's record keeps
the delivery's data version, the file's SHA-256, so a copy of the same bytes
can be told from new content when the records are compared.

Tables have no such time that every engine keeps with one meaning, so there
is no adapter that asks when a table changed. A table refreshed in place
that has a load time column can be checked with a rule on that column.

## A table that grows by month

Teams often load each month into one table, with a column saying which
month the rows came in. `TablePartition` finds the delivery by its values: it
is there when at least one row has them. The run then reads only those rows,
where the engine can, and every check sees only them, so the suite needs no
`where=`. Here the two copied months are loaded into one table in memory,
with a `month` column:

```python
import pyarrow.parquet as pq

loaded = []
for month in (date(2024, 1, 1), date(2024, 2, 1)):
    rows = pq.read_table(Path("trips", f"green_tripdata_{month:%Y-%m}.parquet"))
    loaded.append(rows.append_column("month", pa.array([month] * rows.num_rows)))
green_trips = qa.sources.InMemory(pa.concat_tables(loaded), name="green_trips")

for month in (date(2024, 2, 1), date(2024, 3, 1)):
    suite = qa.Suite(
        "green_taxi_trips",
        dataset=green_trips,
        delivery=qa.Delivery(availability=qa.delivery.TablePartition(month=month)),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    print(month, result.status, result.row_count, result.delivery.availability.message)
```

```text
2024-02-01 passed 53577 None
2024-03-01 failed 0 no rows where month is 2024-03-01
```

The same suite works on a table in BigQuery, Snowflake, SQL Server,
PostgreSQL, MySQL or Trino, and on a Spark DataFrame, and decides the same
way on each. `Table()` checks only that the table is there.

## Which adapter applies

Each adapter applies to one kind of source, and a suite refuses one that
does not apply, before anything is read, naming those that do.

| Adapter | Applies to | There when |
| --- | --- | --- |
| `qa.delivery.File(**values)` | a file | the file exists |
| `qa.delivery.FileChangedSince(t, **values)` | a file | it was last written at or after `t` |
| `qa.delivery.Folder(**values)` | a folder of files | the folder holds files |
| `qa.delivery.FilePartition(**values)` | a folder of files | there are files for the values |
| `qa.delivery.Table(**values)` | a table, a DataFrame, data in memory | the table exists |
| `qa.delivery.TablePartition(**values)` | a table, a DataFrame, data in memory | at least one row has the values |

Every adapter takes the values its delivery is for, such as `month=month`.
The partition adapters also use them to find the delivery's files or rows;
the others only name it.

## What arrived

The values make the run's `delivery_key`, the same way for every adapter:
`month=2024-01-01` for every run of January, a rerun too. Without values the
key is None, and the suite has one delivery, never named; a delivery that
comes again, every day or month, needs its values to be told apart.

Each run also keeps what arrived, with one meaning whatever the adapter:
how many rows the delivery holds, when its data was last written, and its
data version, where the same version means the same data. Here are January's
file, and February's rows in the team's table:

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
    print(arrived.key, arrived.observed_rows)
    print("  written at:  ", arrived.written_at)
    print("  data version:", arrived.data_version)
```

```text
month=2024-01-01 56551
  written at:   2024-03-21 15:35:45+00:00
  data version: sha256:1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad
month=2024-02-01 53577
  written at:   None
  data version: None
```

A file says when it was last written, and its SHA-256 is its version. A
table's last change and version are the whole table's, not one month's, so
for part of a table they are None: its rows, and its checks, describe it.


## The record of a delivery

The run's record keeps the delivery's facts in `run`, under `delivery_`: its
key, such as `month=2024-03-01`, its status, when the run looked, the rows
counted, when its data was last written, and its data version. Each step is a line of `delivery_steps`, with its status, its
reason, what stopped it, its statement and its message. The files found are
`source_files`, the columns read `source_columns`, and each way they differ
from those expected a line of `schema_mismatches`. The declaration is
`delivery_definition`, whose `delivery_version` names it without this run's
values, so the runs of every month share it. Here is the record of the last
run above, for March:

```python
saved = result.to_dict()
print(saved["delivery_definition"]["adapter"], saved["run"]["delivery_status"])
print(saved["run"]["delivery_key"])
```

```text
table_partition failed
month=2024-03-01
```

`qa.records.to_tables()` gives each step of a run's delivery a row of the
`delivery_steps` table, with its status and its reason, so the deliveries that
were late, unreadable or not as expected can be counted over a quarter, by
reason.
