# How it fits together

<!-- live -->

[Your first real run](getting-started.md) checked a month of New York taxi
trips. This page names the parts you used there, adds the one it did not
need, and explains what happens during a run and the promises Quollara keeps
while it runs. The examples continue with the same file.

## The parts

### Source: where the data is

A source says where data lives and how to read it: a file on disk or at a
URL, a folder of files, a table in a warehouse such as BigQuery, a Spark
DataFrame, or data you already hold in memory. Creating a source reads
nothing. Each run reads it afresh, so a run checks the data as it is at that
moment. [Sources](sources/README.md) lists them all.

### Rule and check: what must be true

A rule is a kind of promise about rows, such as "has no missing values"
(`NotNull`) or "is within a range" (`Between`). A check is a rule applied to
your columns, with your options: `qa.rules.Between("fare_amount", 0, None)` is
a check. Quollara has [fifteen built-in rules](rules/README.md), and
`Satisfies` takes a condition of your own. Each check describes itself in
plain words, and you can try it on a few rows you write before it meets real
data.

### Suite: the checks for one dataset

A suite puts a dataset together with its checks, under a name. It also holds
what applies to every check: which rows to check, what counts as a missing
value, and, if the data arrives as deliveries, what each delivery must be.

### Runtime: what computes the checks

A runtime reads the data through its source and computes every check.
`PolarsRuntime()` computes in your Python process. The runtimes of BigQuery,
Snowflake, SQL Server, PostgreSQL, MySQL, Trino and Spark compute inside
their engine, so the data stays where it is and only the results come back.
The checks do not change when the runtime does:
[running on another engine](engines.md) runs one suite both ways.

### Delivery: did the data arrive as agreed

Rows that never arrived break no check: a month whose file is missing, or
holds only a header, has no rows to fail. When data arrives in deliveries,
such as one file a month, a suite can say what each delivery must be: there,
readable, with the agreed columns, and with enough rows. The run decides
those first, and runs the checks only on a delivery that is as agreed.
[Your first real run](getting-started.md#check-that-each-month-arrived-as-agreed)
showed it on two of the TLC's monthly files, and
[checking the delivery](delivery.md) covers every way to check one.

### Record: what the run found

Every run returns a result, which you can show as a report or save as a JSON
record. The record keeps what was read, when, and what identifies it; each
check's words, the version of its definition, its counts and its outcome; and
why anything could not be decided. Many records together become tables, so
you can follow quality over months.

## What happens in a run

```mermaid
flowchart LR
    suite["Suite<br/>checks, rows, delivery"]
    source["Source<br/>where the data is"]
    look["Delivery<br/>there? readable?<br/>agreed columns?<br/>enough rows?"]
    runtime["Runtime<br/>one read, every check<br/>computed together"]
    decide["Each check decides<br/>passed or failed"]
    record["Result<br/>report and record"]

    suite --> look
    source --> look
    look -- "as agreed" --> runtime --> decide --> record
    look -- "not as agreed" --> record
```

When you call `qa.run`, the run first looks for the delivery, if the suite
has one, and decides whether it is there before reading it. It then reads the
data once, through the runtime. With a delivery, it decides whether the data
could be read, has the agreed columns and has enough rows; if not, the run
fails and no check runs. Next it checks every check's columns and types
against what was read, and computes all the checks together on that one read.
Each check then decides from its computed values whether it passed. Last, if
you asked for them, the run collects the failing rows from the same read, and
records everything it did.

## The promises Quollara keeps

### Each check means the same thing everywhere

Quollara defines what every rule computes, including what happens to missing
values, floating-point rounding and dates. That definition is what
`qa.testing.evaluate` runs on the rows you write, and every runtime is tested
against it. So a check gives the same answer on your laptop and in your
warehouse, and when one engine cannot compute a check exactly as defined, the
check reports an error rather than a different answer. You can move a suite
from one engine to another and compare the results like for like.

### A problem in one check stays in that check

A check that cannot be computed is an `ERROR`, with the reason, and the other
checks run as usual. Here one check names a column the file does not have:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
suite = qa.Suite(
    "green_taxi_trips",
    dataset=trips,
    checks=[qa.rules.NotNull("passengers"), qa.rules.NotNull("passenger_count")],
)
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
green_taxi_trips: ERROR

Summary
  Checks            0 passed, 0 warned, 1 failed, 1 error (2 checks)
  Rows read         56551
  Suite version     0c358a9794de

Data
  Dataset           green_tripdata_2024-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Source kind       file
  Data as of        2026-11-24T15:33:31+00:00
  Modified at       2024-03-21T15:35:45+00:00
  Fingerprint       sha256 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
ERROR    not_null:passengers                                                  —          —         —
         passengers has no missing values
         Could not compute the check: column 'passengers' not found.
         Check the names against the data's columns.
FAILED   not_null:passenger_count                                        93.96%       100%      3415
         passenger_count has no missing values
         3415 of 56551 rows are missing passenger_count

Run
  Run ID            1cbc2531-0d85-433a-a176-776de420f7a3
  Started at        2026-11-24T15:33:31+00:00
  Duration          0.57 s
  Runtime           polars
  Quollara version  0.1.0
```

### FAILED is about the data; ERROR is about the run

The two words never mean the same thing. `FAILED` means Quollara looked at the
data and it broke a promise: here, 3,415 trips have no passenger count.
`ERROR` means Quollara could not find out, because a check could not be
computed, or the data could not be read at all: then every check is
`NOT_RUN`, and the result says which step stopped and why. A broken check, an
expired password or a network failure therefore never looks like bad data,
and bad data never looks like a broken pipeline. A delivery that is not as
agreed, such as a missing file, is a finding about the data, so it is
`FAILED` too.

### Every check sees the same data

The run reads the data once and computes every check on that read, so two
checks never disagree because the data changed between them. The record says
how that read was held steady, such as a copy of the file, or a point in time
in a warehouse.

### Your rows stay yours

Results, reports and records hold counts and facts about your data, such as
the lowest and highest fare, but never its rows. You can keep them wherever
your team keeps history. You see the failing rows only when you ask the run
for them, and they stay in your process.

### Every change leaves a trace

Each check's definition has a version, kept in every record. Relax a check,
and its version changes, so a month that passed because the check was
relaxed stays apart from a month that passed because the data was repaired.

## Next

[Checking the delivery](delivery.md) uses the TLC's monthly files to check
that each month arrived, could be read, and kept its agreed columns.
[The built-in rules](rules/README.md) has a page for each rule, and
[results](results.md) and [reports and records](records.md) explain what a
run gives back.
