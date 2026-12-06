# Measure delivery SLOs

Saved records can tell a team when it first observed a delivery and when a run
first passed every requirement. Join attempts to the team's calendar to measure
either service-level objective (SLO). The team chooses the measure, deadline
and denominator.

This example models two working weeks of a vendor price feed. It runs real
checks on local files. The schedule, write times and incidents are simulated.

## Price feed history

Create a record for each scheduled attempt, including the retry. Each step
below adds one day, or one kind of incident, to the feed's history.

### The vendor's files

The vendor writes one CSV file of prices per day into a landing folder. These
helpers write that file, with a chosen write time, so the history can include
late and broken deliveries.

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
    """Builds one day's file: a price for each security.

    Args:
        day: The day the prices are for; it sets the cents of each price.
        missing: How many of the first securities have no price.
        rows: How many securities the file lists.

    Returns:
        The file's CSV text, with a header row.
    """
    lines = ["isin,price,currency"]
    for i in range(rows):
        price = "" if i < missing else f"{100 + i + day.day / 100:.2f}"
        lines.append(f"XS{i:04d},{price},EUR")
    return "\n".join(lines) + "\n"


def deliver(day: date, text: str, at: str = "06:40") -> None:
    """Writes one day's file into the landing folder, as the vendor would.

    Args:
        day: The day the file is for; it names the file.
        text: The file's contents.
        at: The time of that day, in UTC, that the file was written.
    """
    path = os.path.join(landing, f"prices_{day:%Y%m%d}.csv")
    with open(path, "w") as file:
        file.write(text)
    written = datetime.fromisoformat(f"{day}T{at}+00:00").timestamp()
    os.utime(path, (written, written))
```

### The morning check

The team checks each day's file in the morning. The delivery must arrive with
the agreed columns, and the prices must be present and within bounds. The check
also notes when the scheduler started it, for the calendar joins below.

```python
schedule = []
records = []


def check(day: date, mostly: float = 0.98, clock: str = "06:55") -> dict:
    """Runs the morning check of one day's prices.

    Args:
        day: The delivery to check, by its file date.
        mostly: The share of prices that must be present.
        clock: The time of that day, in UTC, that the scheduler started it.

    Returns:
        The run's record, ready to save. The run's scheduled start is added
        to ``schedule``.
    """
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
            expected_schema=qa.Schema([
                ("isin", pa.string()),
                ("price", pa.float64()),
                ("currency", pa.string()),
            ]),
        ),
        checks=[
            qa.rules.NotNull("price", mostly=mostly),
            qa.rules.Between("price", 0, 1000),
        ],
    )
    record = qa.run(suite, runtime=PolarsRuntime()).to_dict()
    start = datetime.fromisoformat(f"{day}T{clock}+00:00")
    schedule.append({
        "run_id": record["run"]["run_id"],
        "scheduled_start": start,
    })
    return record
```

### Days that go well

On 2 and 4 November the file arrives on time and passes.

```python
for day in (2, 4):
    deliver(date(2026, 11, day), prices(date(2026, 11, day)))
    records.append(check(date(2026, 11, day)))
```

### A late file and its rerun

On 3 November the first check finds no file. The file arrives later, and a
rerun passes. The delivery now has two attempts with the same delivery key.

```python
records.append(check(date(2026, 11, 3)))
deliver(date(2026, 11, 3), prices(date(2026, 11, 3)), at="09:15")
records.append(check(date(2026, 11, 3), clock="09:20"))
```

### A broken row

On 5 November one row loses its last field, so the file cannot be read.

```python
deliver(
    date(2026, 11, 5),
    "isin,price,currency\nXS0000,101.05,EUR\nXS0001,99.10\n",
)
records.append(check(date(2026, 11, 5)))
```

### A missed run

On 6 November the scheduler is down. The file arrives, but no run checks it, so
no record exists for that delivery.

```python
deliver(date(2026, 11, 6), prices(date(2026, 11, 6)))
```

### A changed schema

On 9 November the vendor adds a column and writes one price as text. The schema
check fails, and the row checks do not run.

```python
deliver(
    date(2026, 11, 9),
    "isin,price,currency,venue\nXS0000,101.09,EUR,X\nXS0001,n/a,EUR,X\n",
)
records.append(check(date(2026, 11, 9)))
```

### Wrong prices

On 10 November the delivery is as agreed, but some prices are missing and one
is out of bounds. The row checks fail.

```python
text = prices(date(2026, 11, 10), missing=2).replace("149.10", "14910.00")
deliver(date(2026, 11, 10), text)
records.append(check(date(2026, 11, 10)))
```

### A relaxed check and a resent file

From 11 November the team accepts 90% of prices present, so the check's version
changes. On 12 November the vendor resends an older file, which passes. On 13
November too many prices are missing even for the relaxed check. Records keep
each of these facts for later analysis.

```python
deliver(date(2026, 11, 11), prices(date(2026, 11, 11), missing=4))
records.append(check(date(2026, 11, 11), mostly=0.9))
deliver(date(2026, 11, 12), prices(date(2026, 11, 4)))
records.append(check(date(2026, 11, 12), mostly=0.9))
deliver(date(2026, 11, 13), prices(date(2026, 11, 13), missing=6))
records.append(check(date(2026, 11, 13), mostly=0.9))
print(f"Records:  {len(records)}")
```

```text
Records:  10
```

## Attempt and delivery counts

Convert the records into tables for Polars SQL.

```python
tables = qa.records.to_tables(records)
sql = pl.SQLContext({
    name: pl.from_arrow(table) for name, table in tables.items()
})
pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
    tbl_width_chars=120,
    fmt_str_lengths=80,
    float_precision=2,
)


def query(text: str) -> None:
    """Runs a query on the record tables and prints its result as a table."""
    print(sql.execute(text, eager=True))


query(
    "SELECT COUNT(*) AS runs, COUNT(DISTINCT delivery_key) AS deliveries FROM runs"
)
```

```text
| runs | deliveries |
|------|------------|
| 10   | 9          |
```

The counts have different units. A retry adds an attempt. The calendar can also
include an expected delivery with no attempt. [Record tables](record-tables.md)
defines the unit of each table.

## Latest state

Select one attempt per suite and dated delivery before presenting its current
state.

For this retrospective simulation, shift each actual run's observation and
completion offsets to the model schedule. In production, use the runs table
directly with the recorded timestamps. The run ID breaks ties between equal
start times.

```python
sql.register("schedule", pl.DataFrame(schedule))
sql.register(
    "attempts",
    sql.execute("""
SELECT r.* EXCLUDE (started_at, delivery_looked_at, finished_at),
       s.scheduled_start AS started_at,
       s.scheduled_start + (r.delivery_looked_at - r.started_at) AS delivery_looked_at,
       s.scheduled_start + (r.finished_at - r.started_at) AS finished_at
FROM runs r JOIN schedule s USING (run_id)
"""),
)
sql.register(
    "latest",
    sql.execute("""
SELECT * EXCLUDE (attempt) FROM (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY suite, delivery_key ORDER BY started_at DESC, run_id DESC
    ) AS attempt FROM attempts
) WHERE attempt = 1
"""),
)
query(
    "SELECT delivery_key, status, delivery_status FROM latest ORDER BY delivery_key"
)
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

## Delivery deadlines

Define the due instant for every expected delivery in UTC.

```python
days = [date(2026, 11, d) for d in (2, 3, 4, 5, 6, 9, 10, 11, 12, 13)]
calendar = pl.DataFrame({
    "asset": "prices",
    "delivery_key": [f"file_date={d}" for d in days],
    "week": [d.isocalendar().week for d in days],
    "due_at": [datetime(d.year, d.month, d.day, 7, tzinfo=UTC) for d in days],
}).with_columns(pl.col("due_at").dt.cast_time_unit("us"))
sql.register("calendar", calendar)
```

```python
sql.register(
    "observations",
    sql.execute("""
SELECT a.suite, a.delivery_key,
       MIN(CASE WHEN f.run_id IS NOT NULL THEN a.delivery_looked_at END) AS first_seen,
       MIN(CASE WHEN a.status = 'passed' THEN a.finished_at END) AS first_passed,
       COUNT(*) AS attempts
FROM attempts a
LEFT JOIN (SELECT DISTINCT run_id FROM source_files) f ON f.run_id = a.run_id
GROUP BY a.suite, a.delivery_key
"""),
)
sql.register(
    "deadlines",
    sql.execute("""
SELECT c.*, o.attempts, o.first_seen <= c.due_at AS observed_by_due,
       o.first_passed <= c.due_at AS passed_by_due, l.status AS latest_status
FROM calendar c LEFT JOIN observations o
  ON o.suite = c.asset AND o.delivery_key = c.delivery_key
LEFT JOIN latest l ON l.suite = c.asset AND l.delivery_key = c.delivery_key
"""),
)
query("""
SELECT delivery_key, attempts, observed_by_due, passed_by_due, latest_status
FROM deadlines ORDER BY delivery_key
""")
```

```text
| delivery_key         | attempts | observed_by_due | passed_by_due | latest_status |
|----------------------|----------|-----------------|---------------|---------------|
| file_date=2026-11-02 | 1        | true            | true          | passed        |
| file_date=2026-11-03 | 2        | false           | false         | passed        |
| file_date=2026-11-04 | 1        | true            | true          | passed        |
| file_date=2026-11-05 | 1        | true            | null          | failed        |
| file_date=2026-11-06 | null     | null            | null          | null          |
| file_date=2026-11-09 | 1        | true            | null          | failed        |
| file_date=2026-11-10 | 1        | true            | null          | failed        |
| file_date=2026-11-11 | 1        | true            | true          | passed        |
| file_date=2026-11-12 | 1        | true            | true          | passed        |
| file_date=2026-11-13 | 1        | true            | null          | failed        |
```

For these single-file local deliveries, a file entry is evidence that the
lookup found a member, even if parsing later failed. Use the first such
observation for presence, and the first completed PASSED run for all
requirements, including row checks. A missing observation stays unknown. It
earns no credit in the calendar denominator. A later successful retry can
restore usability after a missed deadline.

## Weekly on-time rates

Count each due delivery once under each policy.

```python
query("""
SELECT week, COUNT(*) AS due,
       COUNT(*) FILTER (WHERE observed_by_due) AS observed,
       COUNT(*) FILTER (WHERE passed_by_due) AS passed,
       AVG(CASE WHEN observed_by_due THEN 1.0 ELSE 0.0 END) AS observed_rate,
       AVG(CASE WHEN passed_by_due THEN 1.0 ELSE 0.0 END) AS passed_rate
FROM deadlines GROUP BY week ORDER BY week
""")
```

```text
| week | due | observed | passed | observed_rate | passed_rate |
|------|-----|----------|--------|---------------|-------------|
| 45   | 5   | 3        | 2      | 0.60          | 0.40        |
| 46   | 5   | 5        | 2      | 1.00          | 0.40        |
```

Use the same calendar window for the numerator and denominator. Compare the
chosen rate with the team's target. The latest status answers a recovery
question. It cannot change an earlier deadline.

## Write time

Compare the storage modification time with the agreed deadline.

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

Copying a file can preserve its modification time. To establish the exact
landing time or assign responsibility for a delay, use the landing system’s
receipt.

## Delivery findings

Join failed steps to their reason codes and inspect schema differences.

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

A malformed record can stop readability. A declared CSV type controls
conversion. The expected schema checks the converted column and can report
invalid values.

## Did a check get worse over time?

Compare the observed share with the required share and definition on the latest
attempt.

```python
query("""
SELECT delivery_key, LEFT(check_version, 8) AS version, status,
       CAST(passing AS DOUBLE) / applies_to AS present,
       required_minimum AS allowed
FROM check_results
WHERE check_id = 'not_null:price' AND applies_to IS NOT NULL
    AND run_id IN (SELECT run_id FROM latest)
ORDER BY delivery_key
""")
```

```text
| delivery_key         | version  | status | present | allowed |
|----------------------|----------|--------|---------|---------|
| file_date=2026-11-02 | 03d4ac46 | passed | 1.00    | 0.98    |
| file_date=2026-11-03 | 03d4ac46 | passed | 1.00    | 0.98    |
| file_date=2026-11-04 | 03d4ac46 | passed | 1.00    | 0.98    |
| file_date=2026-11-10 | 03d4ac46 | failed | 0.96    | 0.98    |
| file_date=2026-11-11 | e6198f7d | passed | 0.92    | 0.9     |
| file_date=2026-11-12 | e6198f7d | passed | 1.00    | 0.9     |
| file_date=2026-11-13 | e6198f7d | failed | 0.88    | 0.9     |
```

## Check coverage

Inspect stopped attempts and then find expected columns outside the
declarations for one run.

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

```python
sql.register(
    "chosen",
    sql.execute("""
SELECT run_id, delivery_version FROM latest
WHERE suite = 'prices' AND delivery_key = 'file_date=2026-11-13'
"""),
)
query("""
SELECT e.column_name FROM expected_columns e
JOIN chosen a ON a.delivery_version = e.delivery_version
WHERE e.column_name NOT IN (
    SELECT k.column_name FROM check_results c JOIN check_columns k USING (check_version)
    WHERE c.run_id IN (SELECT run_id FROM chosen)
)
ORDER BY e.ordinal_position
""")
```

```text
| column_name |
|-------------|
| isin        |
| currency    |
```

This coverage query counts referenced columns, including row selections. To
establish whether a check ran, inspect its outcome. Use error fields for ERROR
and stopped_by for NOT_RUN.

## Repeated content

Look for identical file digests across distinct deliveries.

```python
query("""
SELECT sha256, COUNT(DISTINCT delivery_key) AS deliveries
FROM source_files WHERE suite = 'prices' AND sha256 IS NOT NULL
GROUP BY sha256 HAVING COUNT(DISTINCT delivery_key) > 1
ORDER BY sha256
""")
```

```text
| sha256                                                           | deliveries |
|------------------------------------------------------------------|------------|
| f59c506a71189b1a26c214de390aaf8c7d50711d88a2bea2d6f3b42fb09d8cf2 | 2          |
```

An identical price file under a new date merits investigation. A reference list
may legitimately repeat. Interpret the digest with the feed's contract.
