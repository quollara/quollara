# Availability

<!-- live -->

Availability is the first step of a delivery: the run decides whether the
delivery is there before it reads anything. An availability adapter says how
to find the delivery: as one file, as a file written since a time, as the
files in a folder that are for a date, or as the rows of a table that are for
a date.

A delivery that is not there fails with a reason, such as `file_missing`, and
no check runs. Run the check when the delivery is due, and a failed
availability step tells you that it is late.

## One file

`qa.delivery.File()` requires the source's file to be there. This file is
there; the next month's is not.

```python
from pathlib import Path

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

Path("prices_2026-11.csv").write_text(
    "id,price\n001,12.50\n",
    encoding="utf-8",
)


def monthly_prices(month: str) -> qa.Suite:
    """Declares the checks of one month's prices file.

    Args:
        month: The month the file is for, such as "2026-11".

    Returns:
        A suite whose delivery is that month's file.
    """
    return qa.Suite(
        "prices",
        dataset=qa.sources.File(f"prices_{month}.csv"),
        delivery=qa.Delivery(availability=qa.delivery.File(month=month)),
        checks=[qa.rules.NotNull("price")],
    )


for month in ("2026-11", "2026-12"):
    result = qa.run(monthly_prices(month), runtime=PolarsRuntime())
    step = result.delivery.availability
    print(month)
    print(f"  Availability:      {step.status.value}")
    print(f"  Reason:            {step.reason}")
    print(f"  Check stopped by:  {result.checks[0].stopped_by}")
```

```text
2026-11
  Availability:      passed
  Reason:            None
  Check stopped by:  None
2026-12
  Availability:      failed
  Reason:            file_missing
  Check stopped by:  availability
```

`month=` names the delivery: the run records it in the delivery's key, so
every run for the same month is recorded under the same delivery. See
[What arrived](arrived.md).

A file that is not there fails availability. An error that stops the run
from looking, such as a refused permission or a network failure, is a run
error instead, so a check that could not look is never reported as a missing
file. Without a delivery, a missing file is a read error, and the checks are
`not_run`.

## A file written since a time

Some producers overwrite the same file in place. `FileChangedSince` requires
the file to be written at or after a time, such as the start of the day the
data is for. The time is the one the file's storage reports: a local file's
modification time, or a web server's `Last-Modified`.

```python
from datetime import UTC, datetime

TLC = "https://d37ci6vzurychx.cloudfront.net/trip-data"
january = qa.sources.File(f"{TLC}/green_tripdata_2024-01.parquet")

for since in (
    datetime(2024, 3, 1, tzinfo=UTC),
    datetime(2024, 4, 1, tzinfo=UTC),
):
    suite = qa.Suite(
        "green_taxi_trips",
        dataset=january,
        delivery=qa.Delivery(availability=qa.delivery.FileChangedSince(since)),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    print(f"Written since {since.date()}")
    print(f"  Availability:  {result.delivery.availability.status.value}")
    print(f"  Message:       {result.delivery.availability.message}")
```

```text
Written since 2024-03-01
  Availability:  passed
  Message:       None
Written since 2024-04-01
  Availability:  failed
  Message:       last written 2024-03-21T15:35:45+00:00, before 2024-04-01T00:00:00+00:00
```

A newer write time shows that the file was written, not that its content
changed. The record keeps each file's SHA-256, so you can tell a copy of the
same bytes from new data. See [What arrived](arrived.md).

## A month's file in a folder

When a folder holds one file for each date, give the folder a layout that
reads the date from the file names. `FilePartition` then requires the file
for one date. This example copies two months of taxi trips into a local
folder.

```python
from datetime import date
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

for month in (date(2024, 2, 1), date(2024, 3, 1)):
    suite = qa.Suite(
        "green_taxi_trips",
        dataset=trips,
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(month=month)
        ),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    step = result.delivery.availability
    # The message names the full path; shown here from this folder.
    message = (step.message or "").replace(str(Path.cwd()), ".")
    print(month)
    print(f"  Availability:  {step.status.value}")
    print(f"  Rows:          {result.row_count}")
    print(f"  Message:       {message or None}")
```

```text
2024-02-01
  Availability:  passed
  Rows:          53577
  Message:       None
2024-03-01
  Availability:  failed
  Rows:          None
  Message:       no file ./trips/green_tripdata_2024-03.parquet
```

The layout turns the date in each name into a `month` column. The run then
reads only the files for the month it looks for. See
[Folders](../sources/folders.md) for folders named by date, such as
`file_date=2026-11-12/`.

## A partition of a table

When a table grows by one partition for each date, `TablePartition` requires
rows for one date. The run then checks only those rows.

```python
import pyarrow as pa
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
    print(f"  Availability:  {result.delivery.availability.status.value}")
    print(f"  Rows:          {result.row_count}")
    print(f"  Message:       {result.delivery.availability.message}")
```

```text
2024-02-01
  Availability:  passed
  Rows:          53577
  Message:       None
2024-03-01
  Availability:  failed
  Rows:          0
  Message:       no rows where month is 2024-03-01
```

The same declaration works on a table in a warehouse, with its source and
runtime:

<!-- skip: needs a PostgreSQL table with a date column named month -->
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

## Choose an adapter

| Adapter | Source | The delivery is there when |
| --- | --- | --- |
| `File` | `File` | the file is there |
| `FileChangedSince` | `File` | the file was written at or after a time |
| `Folder` | `Folder` | the folder holds files that the source selects |
| `FilePartition` | `Folder` with a layout | the folder holds files for the named values |
| `Table` | a table, a DataFrame or data in memory | the table is there |
| `TablePartition` | a table, a DataFrame or data in memory | the table has rows with the named values |

A suite with a delivery takes its rows from the adapter, so it cannot also
have a `where=`. To check some rows of a table, use `TablePartition`.
