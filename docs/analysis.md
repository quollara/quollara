# Analysing records

Each run gives a record. Kept over weeks, the records answer the questions a
team asks about its data: was each delivery there when it was due, why one
could not be used, what changed in its columns, whether a check got worse
over time, and what nobody checks. This page builds a short history, turns
it into tables with `qa.records.to_tables()`, and answers each question with
SQL, showing the query, its result, and how to read it.

The queries run on Polars SQL, which comes with Quollara, so the page runs
as it is. The tables are plain Arrow tables, so the same queries run in
DuckDB, BigQuery or any warehouse with small changes;
[a year of records](analysis-taxi.md) does it on fifteen months of a real
public feed, and in Snowflake and BigQuery.

## A history to analyse

A vendor sends a price file every business day, `prices_20261102.csv` and so
on, into a landing folder, by 07:00. Each morning a scheduler checks that
day's delivery: is the file there, can it be read, does it have the expected
columns, and are its prices present and in range. This code plays two weeks
of that, with the things that go wrong in real deliveries. Each record is
kept, as a pipeline would store it.

```python
import os
from datetime import UTC, date, datetime

import polars as pl
import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

landing = os.path.join("landing", "prices")
os.makedirs(landing)


def prices(day: date, missing: int = 0, rows: int = 50) -> str:
    """One day's file: a price for each security, some of them missing."""
    lines = ["isin,price,currency"]
    for i in range(rows):
        price = "" if i < missing else f"{100 + i + day.day / 100:.2f}"
        lines.append(f"XS{i:04d},{price},EUR")
    return "\n".join(lines) + "\n"


def deliver(day: date, text: str, at: str = "06:40") -> None:
    """The vendor writes one day's file, at a time of that day."""
    path = os.path.join(landing, f"prices_{day:%Y%m%d}.csv")
    with open(path, "w") as file:
        file.write(text)
    written = datetime.fromisoformat(f"{day}T{at}+00:00").timestamp()
    os.utime(path, (written, written))


def check(day: date, mostly: float = 0.98) -> dict:
    """The morning's check of one day's prices; returns its record."""
    suite = qa.Suite(
        "prices",
        dataset=qa.sources.Folder(
            landing,
            format=qa.formats.Csv(schema={"price": pa.float64()}),
            layout=qa.layouts.Names("prices_{file_date:%Y%m%d}.csv"),
            name="prices",
        ),
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=day),
            expected_schema=qa.Schema(
                [
                    ("isin", pa.string()),
                    ("price", pa.float64()),
                    ("currency", pa.string()),
                ]
            ),
        ),
        checks=[
            qa.rules.NotNull("price", mostly=mostly),
            qa.rules.Between("price", 0, 1000),
        ],
    )
    return qa.run(suite, runtime=PolarsRuntime()).to_dict()


records = []
for day in (2, 4):
    deliver(date(2026, 11, day), prices(date(2026, 11, day)))
    records.append(check(date(2026, 11, day)))
# 3 November: the file is late. The first check finds nothing, a rerun passes.
records.append(check(date(2026, 11, 3)))
deliver(date(2026, 11, 3), prices(date(2026, 11, 3)), at="09:15")
records.append(check(date(2026, 11, 3)))
# 5 November: a row lost its last field.
deliver(date(2026, 11, 5), "isin,price,currency\nXS0000,101.05,EUR\nXS0001,99.10\n")
records.append(check(date(2026, 11, 5)))
# 6 November: the scheduler was down, so nobody checked.
deliver(date(2026, 11, 6), prices(date(2026, 11, 6)))
# 9 November: the vendor added a column, and wrote one price as text.
deliver(
    date(2026, 11, 9),
    "isin,price,currency,venue\nXS0000,101.09,EUR,X\nXS0001,n/a,EUR,X\n",
)
records.append(check(date(2026, 11, 9)))
# 10 November: two prices are missing, and one is 100 times too big.
text = prices(date(2026, 11, 10), missing=2).replace("149.10", "14910.00")
deliver(date(2026, 11, 10), text)
records.append(check(date(2026, 11, 10)))
# From 11 November, the team relaxes the rule to 90% of prices present.
deliver(date(2026, 11, 11), prices(date(2026, 11, 11), missing=4))
records.append(check(date(2026, 11, 11), mostly=0.9))
# 12 November: the vendor sends the file of 4 November again.
deliver(date(2026, 11, 12), prices(date(2026, 11, 4)))
records.append(check(date(2026, 11, 12), mostly=0.9))
deliver(date(2026, 11, 13), prices(date(2026, 11, 13), missing=6))
records.append(check(date(2026, 11, 13), mostly=0.9))
print(len(records), "records")
```

```text
10 records
```

## The tables

`qa.records.to_tables()` splits the records into tables. `runs` has one row
per run, with its source and its delivery. The facts have one row per thing a
run saw or decided: `delivery_steps`, `check_results`, `source_files`,
`source_columns` and `schema_mismatches`. Every fact repeats its run's
`run_id`, `suite`, `delivery_key` and `started_at`, so most questions read
one table. The dimensions describe what was declared, once per version, and
two catalogues give each code its meaning, `reasons` and `mismatch_kinds`.
[Records as tables](records.md#records-as-tables) describes each table.

Here each table becomes a Polars SQL table, and Polars prints results as
plain tables:

```python
tables = qa.records.to_tables(records)
sql = pl.SQLContext({name: pl.from_arrow(table) for name, table in tables.items()})
pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
    tbl_width_chars=120,
    fmt_str_lengths=80,
    float_precision=2,
)


def query(text: str) -> None:
    print(sql.execute(text, eager=True))


query("SELECT COUNT(*) AS runs, COUNT(DISTINCT delivery_key) AS deliveries FROM runs")
```

```text
| runs | deliveries |
|------|------------|
| 10   | 9          |
```

`delivery_key` names a delivery by the values the run looked for, here
`file_date=2026-11-03`. The rerun of 3 November has the same key as its
first run, so the two runs are two attempts at one delivery.

## Is each delivery usable now?

The question of a morning dashboard: for each delivery, the latest run, and
whether it passed. The newest run of each delivery is the one with the
latest `started_at`:

```python
query("""
SELECT delivery_key, status, delivery_status
FROM (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY suite, delivery_key ORDER BY started_at DESC) AS newest
    FROM runs)
WHERE newest = 1
ORDER BY delivery_key
""")
```

```text
| delivery_key         | status | delivery_status |
|----------------------|--------|-----------------|
| file_date=2026-11-02 | passed | passed          |
| file_date=2026-11-03 | passed | passed          |
| file_date=2026-11-04 | passed | passed          |
| file_date=2026-11-05 | failed | failed          |
| file_date=2026-11-09 | failed | failed          |
| file_date=2026-11-10 | failed | passed          |
| file_date=2026-11-11 | passed | passed          |
| file_date=2026-11-12 | passed | passed          |
| file_date=2026-11-13 | failed | passed          |
```

`status` is the run's, `delivery_status` the delivery's. 5 and 9 November
failed as deliveries: the file was there, but not usable, so no check ran.
10 and 13 November were usable deliveries whose prices failed a check. 3
November passed on its rerun. 6 November is not in the list: no run looked
at it, which only the team's calendar can show (below).

## Was each delivery there when it was due?

Quollara knows the runs, not what was expected. Which deliveries are due,
and when, is the team's calendar, kept as a table of its own. Here it is
every business day at 07:00:

```python
days = [date(2026, 11, d) for d in (2, 3, 4, 5, 6, 9, 10, 11, 12, 13)]
calendar = pl.DataFrame(
    {
        "asset": "prices",
        "delivery_key": [f"file_date={d}" for d in days],
        "week": [d.isocalendar().week for d in days],
        "due_at": [datetime(d.year, d.month, d.day, 7, tzinfo=UTC) for d in days],
    }
).with_columns(pl.col("due_at").dt.cast_time_unit("us"))
sql.register("calendar", calendar)
```

When the scheduler runs each check when it is due, the first run of a
delivery tells what was there when it was due. Later runs are retries and
reruns. The first run is a choice the team makes, so it is a view of the
team's, written once:

```python
sql.register("first_runs", sql.execute("""
SELECT * EXCLUDE (attempt)
FROM (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY suite, delivery_key ORDER BY started_at) AS attempt
    FROM runs)
WHERE attempt = 1
"""))
query("""
SELECT c.delivery_key,
       COALESCE(f.delivery_status, 'nobody checked') AS when_due
FROM calendar AS c
LEFT JOIN first_runs AS f
    ON f.suite = c.asset AND f.delivery_key = c.delivery_key
WHERE f.delivery_status IS NULL OR f.delivery_status <> 'passed'
ORDER BY c.delivery_key
""")
```

```text
| delivery_key         | when_due       |
|----------------------|----------------|
| file_date=2026-11-03 | failed         |
| file_date=2026-11-05 | failed         |
| file_date=2026-11-06 | nobody checked |
| file_date=2026-11-09 | failed         |
```

Four deliveries were not usable when due. 3 November failed its first run,
though it passed later. 6 November has no run at all: the calendar expected
it and nobody checked it, which is a gap in the scheduling, not in the data.

## How late was it written?

Each file the run found is a row of `source_files`, with the time the
storage says it was last written. Against the calendar's due time, it says
which files were written late:

```python
query("""
SELECT delivery_key, written_at, written_at - due_at AS late_by
FROM (
    SELECT c.delivery_key, c.due_at, MIN(f.modified_at) AS written_at
    FROM calendar AS c
    JOIN source_files AS f
        ON f.suite = c.asset AND f.delivery_key = c.delivery_key
    GROUP BY c.delivery_key, c.due_at)
WHERE written_at > due_at
""")
```

```text
| delivery_key         | written_at              | late_by |
|----------------------|-------------------------|---------|
| file_date=2026-11-03 | 2026-11-03 09:15:00 UTC | 2h 15m  |
```

The file of 3 November was written at 09:15, two and a quarter hours after it
was due. Every other file was written before 07:00. A late file is the
vendor's; a file written on time and still not there when due would point at
the copy into the landing folder.

The time written is not the time the file arrived. A copy that keeps the
file's times, as `cp -p`, `rsync -t` and many transfer tools do, lands a file
with the vendor's time on it, however late the copy ran. What a run saw is
the evidence of arrival: a run that found the file shows it was there when
the run looked, and one that did not shows it was not, which is the question
[was each delivery there when it was due](#was-each-delivery-there-when-it-was-due)
answers. For the exact moment, keep the landing system's own receipt, such as
a storage event, beside the records.

## Why could a delivery not be used?

A delivery step that failed says why, as a reason code from one catalogue,
such as `file_missing` or `data_invalid`. Codes keep their meaning when
messages are reworded, so failures can be counted and grouped over months.
The `reasons` table gives each code its meaning:

```python
query("""
SELECT s.delivery_key, s.step, s.reason, r.meaning
FROM delivery_steps AS s
JOIN reasons AS r ON r.step = s.step AND r.code = s.reason
WHERE s.status = 'failed'
ORDER BY s.delivery_key, s.started_at
""")
```

```text
| delivery_key         | step            | reason           | meaning                             |
|----------------------|-----------------|------------------|-------------------------------------|
| file_date=2026-11-03 | availability    | file_missing     | no file at the place                |
| file_date=2026-11-05 | readable        | data_invalid     | the data is not valid in its format |
| file_date=2026-11-09 | expected_schema | columns_mismatch | the columns are not as expected     |
```

Each failure stopped at a different step. On 3 November the file was not
there yet. On 5 November it was there, and could not be read: a row had too
few fields. On 9 November it was read, and its columns were not as
expected. The step, the code and the meaning say what to tell the vendor
without opening a log. [Reason codes](reasons.md) lists every code.

## What differed from the expected columns?

When the expected schema fails, each difference is a row of
`schema_mismatches`: its kind, the column, what was expected and what was
there. The `mismatch_kinds` table gives each kind its meaning:

```python
query("""
SELECT m.delivery_key, m.kind, m.column_name, m.expected, m.observed,
       m.invalid, m.values
FROM schema_mismatches AS m
ORDER BY m.delivery_key, m.kind
""")
query("SELECT kind, meaning FROM mismatch_kinds")
```

```text
| delivery_key         | kind                  | column_name | expected | observed | invalid | values |
|----------------------|-----------------------|-------------|----------|----------|---------|--------|
| file_date=2026-11-09 | column_extra          | venue       | null     | string   | null    | null   |
| file_date=2026-11-09 | column_values_invalid | price       | double   | null     | 1       | 2      |
| kind                  | meaning                                                        |
|-----------------------|----------------------------------------------------------------|
| column_missing        | an expected column is not in the source                        |
| column_extra          | the source has a column that is not expected                   |
| column_type_mismatch  | a column's type is not the expected one                        |
| column_values_invalid | values of a column read from text are not of its expected type |
| columns_out_of_order  | the columns are not in the expected order                      |
```

On 9 November the vendor added a column `venue`, which the expected schema
does not allow, and one of the two prices was not a number. A column read
from text, as a CSV's, is read as its expected type, so `invalid` and
`values` count the values that could not be.

## Did a check get worse over time?

A check's result keeps what it measured and what it allowed, for every run.
`check_version` is the SHA-256 of the check's definition, so relaxing the
rule from 98% to 90% gives it a new version, and the two stay apart:

```python
query("""
SELECT delivery_key, LEFT(check_version, 8) AS version, status,
       CAST(passing AS DOUBLE) / applies_to AS present,
       required_minimum AS allowed
FROM check_results
WHERE check_id = 'not_null:price' AND applies_to IS NOT NULL
    AND run_id IN (SELECT run_id FROM first_runs)
ORDER BY delivery_key
""")
```

```text
| delivery_key         | version  | status | present | allowed |
|----------------------|----------|--------|---------|---------|
| file_date=2026-11-02 | 03d4ac46 | passed | 1.00    | 0.98    |
| file_date=2026-11-04 | 03d4ac46 | passed | 1.00    | 0.98    |
| file_date=2026-11-10 | 03d4ac46 | failed | 0.96    | 0.98    |
| file_date=2026-11-11 | e6198f7d | passed | 0.92    | 0.9     |
| file_date=2026-11-12 | e6198f7d | passed | 1.00    | 0.9     |
| file_date=2026-11-13 | e6198f7d | failed | 0.88    | 0.9     |
```

3 November is not listed: its first run found no file, so no check ran.
The share of prices present fell from 100% to 96% on 10 November, which
failed the 98% rule. From 11 November the rule allowed 90%, so 92% passed,
and the share fell to 88% on 13 November; the 100% of 12 November is the
old file sent again, as a question below shows. Split by version, the
history shows that the pass of 11 November came from the relaxed rule, not
from better data. Each check result carries its run's `delivery_key`, so
the table is read alone, with the first runs keeping one run per
delivery.

## What did nobody check?

Two kinds of blind spot hide in a history. The first is checks that did not
run. A check that did not run says what stopped it: the delivery step that
failed, or `run` when the run stopped before its checks:

```python
query("""
SELECT check_id, stopped_by, COUNT(*) AS runs
FROM check_results
WHERE status = 'not_run'
GROUP BY check_id, stopped_by
ORDER BY check_id, stopped_by
""")
```

```text
| check_id       | stopped_by      | runs |
|----------------|-----------------|------|
| between:price  | availability    | 1    |
| between:price  | expected_schema | 1    |
| between:price  | readable        | 1    |
| not_null:price | availability    | 1    |
| not_null:price | expected_schema | 1    |
| not_null:price | readable        | 1    |
```

The price checks did not run on three deliveries, each stopped by a
different delivery step. Those days, nobody knows whether the prices were
right.

The second kind is columns no check looks at. `expected_columns` lists what
the delivery is expected to hold, and `check_columns` what each check
version reads:

```python
query("""
SELECT e.column_name
FROM expected_columns AS e
WHERE e.column_name NOT IN (SELECT column_name FROM check_columns)
ORDER BY e.ordinal_position
""")
```

```text
| column_name |
|-------------|
| isin        |
| currency    |
```

`isin` and `currency` are delivered every day, and no check looks at them: a
missing identifier or an unknown currency would pass unnoticed.

## Was the same content sent again?

Each file a run read has the SHA-256 of its bytes in `source_files`. The same
digest under two delivery keys is the same content sent as two deliveries:

```python
query("""
SELECT sha256, STRING_AGG(delivery_key, ', ') AS deliveries
FROM source_files
WHERE sha256 IS NOT NULL
GROUP BY sha256
HAVING COUNT(DISTINCT delivery_key) > 1
""")
```

```text
| sha256                                                           | deliveries                                 |
|------------------------------------------------------------------|--------------------------------------------|
| f59c506a71189b1a26c214de390aaf8c7d50711d88a2bea2d6f3b42fb09d8cf2 | file_date=2026-11-04, file_date=2026-11-12 |
```

The file of 12 November is the file of 4 November, byte for byte. It passed
every check, since old prices are well-formed prices; only its digest shows
that it is stale.

## How healthy was each week?

A periodic summary, such as the share of each week's deliveries that passed
every step and every check when they were due, is the team's own, built on
the first runs and the calendar. A delivery nobody checked counts as not
passed:

```python
query("""
SELECT c.week, COUNT(*) AS due,
       COUNT(*) FILTER (WHERE f.status = 'passed') AS passed,
       CAST(COUNT(*) FILTER (WHERE f.status = 'passed') AS DOUBLE) / COUNT(*) AS share
FROM calendar AS c
LEFT JOIN first_runs AS f
    ON f.suite = c.asset AND f.delivery_key = c.delivery_key
GROUP BY c.week
ORDER BY c.week
""")
```

```text
| week | due | passed | share |
|------|-----|--------|-------|
| 45   | 5   | 2      | 0.40  |
| 46   | 5   | 2      | 0.40  |
```

Two of five deliveries passed when due in each week. A share is only a
summary: the second week's two include 12 November, whose checks passed on
an old file. The questions above say which deliveries failed, and why.

## What the records decide, and what the team decides

The records hold facts: what each run saw, what it decided, and why. Some
answers need a choice that only the team can make, so they are left to the
team's own tables and views, as on this page. The calendar says which
deliveries are expected and when. The first run of each delivery stands for
"when it was due" only if the scheduler runs each check when due; a team
that checks continuously would pick the first run after the due time
instead. Whether a failed check is red on a dashboard, who is told, and
whether a relaxed rule is acceptable are the team's rules. Keeping them out
of the records keeps the records true whatever the team decides later.

To store the tables, append each run's rows to the warehouse once, keyed by
its `run_id`, and merge the dimensions on their version;
[records as tables](records.md#loading-the-tables-into-a-warehouse) says
how.
