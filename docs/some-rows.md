# Checks on some of the rows

<!-- live -->

A condition can limit one check to some of the rows, or limit a whole run to
them. Both take `where=`, and both work like a filter: a row is in scope only
where the condition is true.

## One check on some of the rows

Every rule takes `where=`. The check then runs as if the data held only the
rows the condition selects. The green taxi trips of January 2024, which New
York City's Taxi and Limousine Commission (TLC) publishes, the data of
[your first real run](getting-started.md), have 182 negative fares. Each
trip records how it was paid: 1 is a card, 2 is cash, 3 is no charge and 4 a
dispute. Here the same check runs on every trip, and on the trips paid by
card or cash alone:

```python
import quollara as qa
from quollara.core import ir
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
paid = ir.col("payment_type").is_in([1, 2])
suite = qa.Suite(
    "green_taxi_trips",
    dataset=trips,
    checks=[
        qa.rules.Between("fare_amount", 0, None),
        qa.rules.Between("fare_amount", 0, None, where=paid, name="paid_fare"),
    ],
)
for check in qa.run(suite, runtime=PolarsRuntime()).checks:
    print(check.check_id, check.status, check.applies_to, check.failing)
    print("   ", check.statement)
```

```text
between:fare_amount failed 56551 182
    fare_amount is at least 0. Rows missing fare_amount are skipped.
paid_fare passed 52573 0
    For rows where payment_type is one of 1, 2, fare_amount is at least 0. Rows missing fare_amount are skipped.
```

Every negative fare belongs to a trip that was not paid by card or cash, so
the second check passes. Its sentence begins with "For rows where", and it
applies to the 52,573 trips paid by card or cash. A check that compares
rows, such as `Unique`, compares only the rows in scope.

A row the condition cannot decide, because a value it needs is missing, is
left out, as with any filter. If that value is required, add a `NotNull`
check for it.

Conditions compare with methods: `.eq()`, `.ne()`, `.lt()`, `.le()`, `.gt()`,
`.ge()`, `.is_in()`, `.between()`, `.matches()`, `.is_null()` and
`.is_not_null()`. Join them with `&` for "and" and `|` for "or", and negate one
with `~`. [Conditions](conditions.md) explains them in full.

The condition does not change the check's ID, so the same rule on the same
column with two different conditions needs `name=` on one of them, as
`paid_fare` above.

## A run on some of the rows

A suite's own `where=` checks only the rows it selects, such as one day of a
table that grows by a day at a time. The run then reads only those rows,
where the source can. The January 2024 file holds two trips that started on
31 December 2023; this suite checks January's trips alone:

```python
from datetime import datetime

in_january = ir.col("lpep_pickup_datetime").between(
    datetime(2024, 1, 1), datetime(2024, 1, 31, 23, 59, 59)
)
january = qa.Suite(
    "green_taxi_trips",
    dataset=trips,
    where=in_january,
    checks=[qa.rules.NotNull("passenger_count")],
)
result = qa.run(january, runtime=PolarsRuntime())
print(result.row_count)
print(result.where)
print(result.slice)
```

```text
56549
lpep_pickup_datetime is between 2024-01-01 00:00:00 and 2024-01-31 23:59:59
None
```

The run read 56,549 trips, the file's 56,551 without the two of December.
`result.where` is the condition in words, as the report shows it.

Every check runs as if the table held only those rows, and a check's own
`where=` applies within them. Without a suite `where=`, a run checks every
row.

The date comes from your code, usually your scheduler's run date. Quollara
knows nothing of partitions or of earlier runs.

The condition decides each row from that row alone. It cannot use
`ir.is_duplicated`, which compares rows, or `+`, which can overflow. A
condition that does not fit the data, such as one naming a missing column,
stops the run while reading: no check runs, and `result.error` says why.

Reports show the condition in the Data section, after `Rows`, and "Rows
read" counts only those rows.

### The record of the rows asked for

When the condition is a column equal to a value, or several such conditions
joined with `&`, `result.slice` holds those values. A range, as above, has no
slice, `None`, and the record keeps only its words. Here the suite checks the
trips of one of the two companies that report them, the one with vendor ID
2:

```python
vendor = qa.Suite(
    "green_taxi_trips",
    dataset=trips,
    where=ir.col("VendorID").eq(2),
    checks=[qa.rules.NotNull("passenger_count")],
)
result = qa.run(vendor, runtime=PolarsRuntime())
print(result.row_count, result.slice)
```

```text
49213 {'VendorID': 2}
```

The slice is read from the condition, not from the data, so it is the same
however the condition is written and on every runtime, and it is kept even
when the data could not be read. A run of every row has an empty slice,
`{}`. Records use the slice to group the runs of one day or one part, as
[reports and records](records.md) shows.

### What each source reads

BigQuery reads only the partitions the condition selects, so a table that
requires a partition filter can be checked with one. Trino pins the selected
rows of an Iceberg or Delta Lake table version, or copies only those rows.
Snowflake, SQL Server, PostgreSQL, MySQL and Spark read only those rows.
Files, CKAN tables and data in memory are still read whole, then filtered.

## Comparing today's rows with earlier ones

A check such as "an event ID is new today" needs the earlier rows too. Run it
in a second suite over a wider range of days, and limit the check itself to
today's rows inside its condition. Here a small table of events, two days
of it, stands for a table that grows by a day at a time:

```python
from datetime import date, timedelta

events = qa.sources.InMemory(
    {
        "event_id": [1, 2, 3, 3, None, 4],
        "day": [date(2026, 10, 26)] * 3 + [date(2026, 10, 27)] * 3,
    },
    name="events",
)

run_date = date(2026, 10, 27)
is_today = ir.col("day").eq(run_date)
recent = qa.Suite(
    "events across days",
    dataset=events,
    where=ir.col("day").ge(run_date - timedelta(days=90)),
    checks=[
        qa.rules.Satisfies(
            ~is_today | ~ir.is_duplicated(ir.col("event_id")),
            name="new_ids_are_new",
        )
    ],
)
print(qa.run(recent, runtime=PolarsRuntime()).check("new_ids_are_new").failing)
```

```text
1
```

Today's event 3 repeats an ID from the day before, so it fails.
