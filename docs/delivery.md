# Checks on the delivery

A row-level check judges the rows it is given. When a day's file never
arrives, or arrives with only a header, there are no rows to judge, and
every check passes with nothing to check. A suite with a `delivery=` first
decides the delivery itself: whether it is there, whether it can be read,
whether its columns are as expected, and whether it holds enough rows. Only
then do the checks run. If the delivery is not as expected, the run fails
and says why, and no check runs.

## A file that arrives every day

A vendor drops a price file every morning, named for the day, such as
`prices_20261112.csv`. The scheduler that starts the run, such as cron or
Airflow, knows which day it is, so the suite is built for that day.

```python
from datetime import date

import pyarrow as pa

import quollara as qa

PRICES = qa.Schema(
    [("isin", pa.string()), ("price", pa.float64()), ("currency", pa.string())]
)


def prices_suite(run_date: date) -> qa.Suite:
    return qa.Suite(
        "prices_daily",
        dataset=qa.sources.File(
            f"prices_{run_date:%Y%m%d}.csv",
            format=qa.formats.Csv(schema={"price": pa.float64()}),
        ),
        delivery=qa.Delivery(
            availability=qa.delivery.File(),
            expected_schema=PRICES,
        ),
        checks=[qa.rules.NotNull("price"), qa.rules.Between("price", 0, None)],
    )
```

The file is not there yet, so the run fails. The report says what was
expected, when the run looked, and why the checks did not run:

```python
from quollara.runtimes.polars import PolarsRuntime

result = qa.run(prices_suite(date(2026, 11, 12)), runtime=PolarsRuntime())
qa.report.show(result)
```

<!-- excerpt -->
```text
prices_daily: FAILED
  Delivery          FAILED
Delivery
  Expected          prices_20261112.csv is there
  Availability      FAILED
  Reason            file_missing
  Readable          NOT RUN
  Expected schema   NOT RUN
  Rows              NOT RUN
Not run: the delivery is not there (see Delivery).
```

Quollara keeps no deadlines and reads no calendar. The scheduler decides
when the delivery is due and starts the run then; the run looks when it is
started, and records when it looked. A delivery that arrives late shows as a
failed run followed by a passing run for the same day.

Once the file arrives, the same suite passes:

```python
from pathlib import Path

Path("prices_20261112.csv").write_text(
    "isin,price,currency\nXS0001,101.25,EUR\nXS0002,99.80,EUR\n"
)
result = qa.run(prices_suite(date(2026, 11, 12)), runtime=PolarsRuntime())
print(result.status, result.delivery.status, result.row_count)
```

```text
passed passed 2
```

## What is decided, in order

A delivery is decided in four steps, each after the one before passed:

1. **There.** The delivery's `availability` adapter decides whether it is
   there. A file is looked for without reading it, so a file that is not
   there is never downloaded.
2. **Readable.** The delivery is read. A file that is cut short, a CSV row
   with too few fields, or a file that is not valid Parquet fails here, with
   the reason.
3. **As expected.** If the delivery has an `expected_schema`, its columns are
   compared with it, and every difference is named at once.
4. **Enough rows.** It holds at least `min_rows` rows. The default is 1, so
   an empty delivery fails; `min_rows=0` allows one.

Each step that fails is a finding about the delivery, and the run is
`FAILED`. The step says why in words, and as a reason code, such as
`file_missing` or `data_invalid`, with the facts in its `details`;
[reason codes](reasons.md) lists them all. The steps after it are not
decided, and each says what stopped it, as every check does: here, the step
that failed. A run that could not look at all, because it was not allowed to or
the network failed, is `ERROR`, as any run that could not read its data is:
it says nothing about the delivery.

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
suite has a delivery. Run once, then write down what it read:

```python
for column in result.source.columns:
    print(column.column_name, column.data_type)
```

```text
isin string
price double
currency string
```

The types are printed with Arrow's names. Most are the names you write, as
in `int64` and `pa.int64()`, but a few are not: `double` is `pa.float64()`,
`float` is `pa.float32()`, and `timestamp[us, tz=UTC]` is
`pa.timestamp("us", "UTC")`.

### The schema never changes what is read

The expected schema only checks: it never changes how the delivery is read,
so the checks see the same columns with or without it. A CSV file has no
types of its own, and its columns are text unless its format says their
types, as the price's above. A column expected as a number and read as text
is a difference, such as `price is string, not double`. A value that cannot
be read as its declared type also fails the schema. Here the next day's
file has its columns in another order, and one price that is not a number:

```python
Path("prices_20261113.csv").write_text(
    "isin,currency,price\nXS0001,EUR,101.25\nXS0002,EUR,n/a\n"
)
result = qa.run(prices_suite(date(2026, 11, 13)), runtime=PolarsRuntime())
print(result.delivery.expected_schema.message)
```

```text
price: 1 of 2 values is not a valid double; columns in the order isin, currency, price, not isin, price, currency
```

## A table that grows by day

Many deliveries are rows added to a table, with a column saying which
delivery they came in, such as `file_date`. `TablePartition` finds the
delivery by its values: it is there when at least one row has them. The run
then reads only those rows, where the engine can, and every check sees only
them, so the suite needs no `where=`.

```python
trades = qa.sources.InMemory(
    {
        "file_date": [date(2026, 11, 11), date(2026, 11, 12), date(2026, 11, 12)],
        "quantity": [10, 5, 7],
    },
    name="trades",
)

for day in (date(2026, 11, 12), date(2026, 11, 13)):
    suite = qa.Suite(
        "trades_daily",
        dataset=trades,
        delivery=qa.Delivery(availability=qa.delivery.TablePartition(file_date=day)),
        checks=[qa.rules.Between("quantity", 1, None)],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    print(day, result.status, result.row_count, result.delivery.availability.message)
```

```text
2026-11-12 passed 2 None
2026-11-13 failed 0 no rows where file_date is 2026-11-13
```

The same suite works on a table in BigQuery, SQL Server or Trino, and on a
Spark DataFrame, and decides the same way on each. `Table()` checks only that
the table is there.

## A folder for each day

Files often land in a folder per day, as in a data lake's
`holdings/file_date=2026-11-12/`. A [folder source](sources/folders.md)
reads such a folder, and its layout turns the folder names into a column.
`FilePartition` then finds one day's files, and the run lists and reads only
them:

```python
import pyarrow.parquet as pq

day = Path("holdings/file_date=2026-11-12")
day.mkdir(parents=True)
pq.write_table(
    pa.table({"account_id": ["A1", "A2"], "quantity": [100, 250]}),
    day / "part-0.parquet",
)

holdings = qa.sources.Folder(
    "holdings",
    format=qa.formats.Parquet(),
    layout=qa.layouts.Hive(file_date=pa.date32()),
)
HOLDINGS = qa.Schema([("account_id", pa.string()), ("quantity", pa.int64())])


def holdings_suite(run_date: date) -> qa.Suite:
    return qa.Suite(
        "holdings_daily",
        dataset=holdings,
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=run_date),
            expected_schema=HOLDINGS,
        ),
        checks=[qa.rules.NotNull("account_id"), qa.rules.Between("quantity", 0, None)],
    )


for run_date in (date(2026, 11, 12), date(2026, 11, 13)):
    result = qa.run(holdings_suite(run_date), runtime=PolarsRuntime())
    message = result.delivery.availability.message or ""
    # The message names the full path; shown here from this folder.
    print(run_date, result.status, message.replace(str(Path.cwd()), "."))
```

```text
2026-11-12 passed
2026-11-13 failed no folder ./holdings/file_date=2026-11-13/
```

The layout's `file_date` column is not one of the files' own columns, so
the expected schema need not list it. The same suite reads a lake in object
storage: only the folder's location changes, to `s3://lake/raw/holdings/`.

A folder of dated files works the same way, with
`qa.layouts.Names("prices_{file_date:%Y%m%d}.csv")`: the delivery is there
when the file the values name is, and the message names that file when it
is not.

## A file overwritten in place

Some deliveries replace the same file every day. `FileChangedSince` is there
when the file was last written at or after a time the scheduler gives, by
the time the file's place keeps:

```python
import os
from datetime import UTC, datetime

Path("securities.csv").write_text("isin,name\nXS0001,Alpha\n")
written = datetime(2026, 11, 12, 5, 41, tzinfo=UTC).timestamp()
os.utime("securities.csv", (written, written))

for since in (
    datetime(2026, 11, 12, 5, 0, tzinfo=UTC),
    datetime(2026, 11, 12, 6, 0, tzinfo=UTC),
):
    suite = qa.Suite(
        "securities_daily",
        dataset=qa.sources.File("securities.csv"),
        delivery=qa.Delivery(availability=qa.delivery.FileChangedSince(since)),
        checks=[qa.rules.NotNull("isin")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    print(result.status, result.delivery.availability.message)
```

```text
passed None
failed last written 2026-11-12T05:41:00+00:00, before 2026-11-12T06:00:00+00:00
```

A newer time shows that the file was written, not that its content changed:
copying the same file again gives it a new time too. Each run's record keeps
the file's fingerprint, so a copy of the same bytes can be told from new
content when the records are compared.

Tables have no such time that every engine keeps with one meaning, so there
is no adapter that asks when a table changed. A table refreshed in place
that has a load time column can be checked with a rule on that column.

## Which adapter applies

Each adapter applies to one kind of source, and a suite refuses one that
does not apply, before anything is read, naming those that do.

| Adapter | Applies to | There when |
| --- | --- | --- |
| `qa.delivery.File()` | a file | the file exists |
| `qa.delivery.FileChangedSince(t)` | a file | it was last written at or after `t` |
| `qa.delivery.Folder()` | a folder of files | the folder holds files |
| `qa.delivery.FilePartition(**values)` | a folder of files | there are files for the values |
| `qa.delivery.Table()` | a table, a DataFrame, data in memory | the table exists |
| `qa.delivery.TablePartition(**values)` | a table, a DataFrame, data in memory | at least one row has the values |

## The record of a delivery

The run's record keeps the delivery's facts in `run`, under `delivery_`: its
key, such as `file_date=2026-11-12`, its status, when the run looked, and the
rows counted. Each step is a line of `delivery_steps`, with its status, its
reason, what stopped it, its statement and its message. The files found are
`source_files`, the columns read `source_columns`, and each way they differ
from those expected a line of `schema_mismatches`. The declaration is
`delivery_definition`, whose `delivery_version` names it without this run's
values, so the runs of every day share it.

```python
saved = result.to_dict()
print(saved["delivery_definition"]["adapter"], saved["run"]["delivery_status"])
```

```text
file_changed_since failed
```

`qa.records.to_tables()` gives each step of a run's delivery a row of the
`delivery_steps` table, with its status and its reason, so the deliveries that
were late, unreadable or not as expected can be counted over a quarter, by
reason.
