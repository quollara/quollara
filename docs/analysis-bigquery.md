# Analysing records in BigQuery

[Analysing records](analysis.md) answers a team's questions from a history
it builds on the spot. This page does the same on real data that changes
every day, in BigQuery: it checks a public table day by day, loads the
records' tables into BigQuery, and answers the questions with BigQuery SQL.
Each section shows the query, the result it gave, and how to read it.

The data is Google Trends' `top_terms`, in BigQuery's public datasets
(`bigquery-public-data.google_trends.top_terms`). Each day Google adds a
refresh: the top 25 search terms of each US metro area for the last weeks,
as a new partition of the table, by `refresh_date`. A team that builds on it
would want to know each morning whether the day's refresh arrived, whether it
is complete, and whether its values make sense, and then, over weeks, how
reliable the refreshes are.

The code on this page needs a Google Cloud project with BigQuery and
credentials, so the docs tests do not run it. Its results were captured from
one run on 21 November 2026; a run on another day checks other days and
finds other results.

## What it costs

Every job runs in your project and bills it. Checking one day reads only the
columns the checks use, of that day's partition. Here a usable day billed
about 60 MiB, a short one 10 MiB, and a day with no refresh nothing: the 19
runs billed 644 MiB in all. Loading the tables is free, and each query on
them bills BigQuery's minimum of 10 MiB, since the tables are small. `maximum_bytes_billed` caps every job: a job that would
bill more is refused, bills nothing, and the run's error says so. The last
section reads what each run billed from the records themselves.

## Checking a public table day by day

The suite treats each day's refresh as a delivery. `TablePartition` selects
the rows of one `refresh_date`, so BigQuery reads only that partition. A
refresh is expected to hold the table's seven columns with their types, and
at least 1,300,000 rows: a full refresh in October held 1,375,500. Its terms
must be present, its ranks from 1 to 25, and its scores from 0 to 100.

<!-- skip: needs a Google Cloud project, credentials and the network -->
```python
from datetime import date, timedelta

import pyarrow as pa

import quollara as qa
from quollara.runtimes.bigquery import BigQueryRuntime

project = "your-project"  # the project that runs the jobs, and pays for them
terms = qa.sources.BigQuery(
    project=project, location="US", maximum_bytes_billed=200 * 1024**2
).table("bigquery-public-data.google_trends.top_terms")
expected = qa.Schema(
    [
        ("score", pa.int64()),
        ("rank", pa.int64()),
        ("refresh_date", pa.date32()),
        ("dma_name", pa.string()),
        ("dma_id", pa.int64()),
        ("term", pa.string()),
        ("week", pa.date32()),
    ]
)


def check(day: date) -> qa.RunResult:
    """The morning's check of one day's refresh."""
    suite = qa.Suite(
        "google_trends_top_terms",
        dataset=terms,
        delivery=qa.Delivery(
            availability=qa.delivery.TablePartition(refresh_date=day),
            expected_schema=expected,
            min_rows=1_300_000,
        ),
        checks=[
            qa.rules.NotNull("term"),
            qa.rules.Between("rank", 1, 25),
            qa.rules.Between("score", 0, 100),
        ],
    )
    return qa.run(suite, runtime=BigQueryRuntime())


records = []
for offset in range(19):
    result = check(date(2026, 11, 2) + timedelta(days=offset))
    records.append(result.to_dict())
    print(result.delivery.key, result.status.value)
```

```text
refresh_date=2026-11-02 passed
refresh_date=2026-11-03 passed
refresh_date=2026-11-04 passed
refresh_date=2026-11-05 passed
refresh_date=2026-11-06 passed
refresh_date=2026-11-07 passed
refresh_date=2026-11-08 passed
refresh_date=2026-11-09 passed
refresh_date=2026-11-10 passed
refresh_date=2026-11-11 passed
refresh_date=2026-11-12 failed
refresh_date=2026-11-13 failed
refresh_date=2026-11-14 failed
refresh_date=2026-11-15 failed
refresh_date=2026-11-16 failed
refresh_date=2026-11-17 failed
refresh_date=2026-11-18 failed
refresh_date=2026-11-19 failed
refresh_date=2026-11-20 failed
```

## Loading the tables into BigQuery

`qa.records.to_tables()` gives the tables as Arrow tables, which BigQuery
loads from Parquet. Loading is free. This page loads its tables once, into a
dataset of its own; a pipeline that loads every day appends each run's rows
once, as [records as tables](records.md#loading-the-tables-into-a-warehouse)
explains. List columns, such as a check's `columns`, become repeated
columns.

<!-- skip: needs a Google Cloud project, credentials and the network -->
```python
import pyarrow.parquet as pq
from google.cloud import bigquery

client = bigquery.Client(project=project, location="US")
client.create_dataset("quollara_records", exists_ok=True)
loading = bigquery.LoadJobConfig(
    source_format=bigquery.SourceFormat.PARQUET,
    write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    parquet_options=bigquery.ParquetOptions.from_api_repr(
        {"enableListInference": True}
    ),
)
for name, table in qa.records.to_tables(records).items():
    pq.write_table(table, f"{name}.parquet")
    with open(f"{name}.parquet", "rb") as file:
        client.load_table_from_file(
            file, f"{project}.quollara_records.{name}", job_config=loading
        ).result()
print(sorted(table.table_id for table in client.list_tables("quollara_records")))
```

```text
['check_columns', 'check_definitions', 'check_results', 'delivery_definitions', 'delivery_steps', 'engine_jobs', 'expected_columns', 'mismatch_kinds', 'reasons', 'runs', 'schema_mismatches', 'source_columns', 'source_files', 'warnings']
```

The queries below run with the dataset as their default, so they name the
tables as they are, and each is capped at 100 MiB. Polars prints their
results:

<!-- skip: needs a Google Cloud project, credentials and the network -->
```python
import polars as pl

pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
    tbl_width_chars=120,
    fmt_str_lengths=80,
    float_precision=2,
    tbl_rows=30,
)
asked = bigquery.QueryJobConfig(
    default_dataset=f"{project}.quollara_records",
    maximum_bytes_billed=100 * 1024**2,
)


def query(text: str) -> None:
    job = client.query(text, job_config=asked)
    print(pl.from_arrow(job.to_arrow(create_bqstorage_client=False)))
```

## Did each day's refresh arrive, complete?

Each run's row in `runs` holds its delivery's status and the rows it held:

<!-- skip: needs a Google Cloud project, credentials and the network -->
```python
query("""
SELECT delivery_key, delivery_status, delivery_rows, status
FROM runs
ORDER BY delivery_key
""")
```

```text
| delivery_key            | delivery_status | delivery_rows | status |
|-------------------------|-----------------|---------------|--------|
| refresh_date=2026-11-02 | passed          | 1375500       | passed |
| refresh_date=2026-11-03 | passed          | 1375500       | passed |
| refresh_date=2026-11-04 | passed          | 1375500       | passed |
| refresh_date=2026-11-05 | passed          | 1375500       | passed |
| refresh_date=2026-11-06 | passed          | 1370250       | passed |
| refresh_date=2026-11-07 | passed          | 1370250       | passed |
| refresh_date=2026-11-08 | passed          | 1375500       | passed |
| refresh_date=2026-11-09 | passed          | 1375500       | passed |
| refresh_date=2026-11-10 | passed          | 1375500       | passed |
| refresh_date=2026-11-11 | passed          | 1375500       | passed |
| refresh_date=2026-11-12 | failed          | 1100400       | failed |
| refresh_date=2026-11-13 | failed          | 0             | failed |
| refresh_date=2026-11-14 | failed          | 1205820       | failed |
| refresh_date=2026-11-15 | failed          | 0             | failed |
| refresh_date=2026-11-16 | failed          | 0             | failed |
| refresh_date=2026-11-17 | failed          | 880320        | failed |
| refresh_date=2026-11-18 | failed          | 1100400       | failed |
| refresh_date=2026-11-19 | failed          | 0             | failed |
| refresh_date=2026-11-20 | failed          | 1210440       | failed |
```

`delivery_status` says whether the refresh was usable: there, readable, with
the expected columns and enough rows. `delivery_rows` is how many rows it
held, and `status` is the run's, after the checks too. The first ten days
were complete, with 1,370,250 or 1,375,500 rows. From 12 November, not one
refresh was usable: four days hold no rows at all, and the others hold from
880,320 to 1,210,440. A team building on this table would have been told on
the morning of the 12th, rather than finding out from a strange chart.

## Why was a refresh not usable?

Each failed step says why, as a reason code, which the `reasons` table
explains:

<!-- skip: needs a Google Cloud project, credentials and the network -->
```python
query("""
SELECT s.step, s.reason, r.meaning, COUNT(*) AS days,
       STRING_AGG(SUBSTR(s.delivery_key, 14), ', ' ORDER BY s.delivery_key) AS refreshes
FROM delivery_steps AS s
JOIN reasons AS r ON r.step = s.step AND r.code = s.reason
WHERE s.status = 'failed'
GROUP BY s.step, s.reason, r.meaning
ORDER BY days DESC
""")
```

```text
| step         | reason       | meaning                          | days | refreshes                           |
|--------------|--------------|----------------------------------|------|-------------------------------------|
| rows         | rows_too_few | fewer rows than expected         | 5    | 2026-11-12, 2026-11-14, 2026-11-17, |
|              |              |                                  |      | 2026-11-18, 2026-11-20              |
| availability | rows_missing | the table has no rows with these | 4    | 2026-11-13, 2026-11-15, 2026-11-16, |
|              |              | values                           |      | 2026-11-19                          |
```

Two different problems hide behind "not usable". `rows_missing` is a
refresh that never came: the partition holds no rows. `rows_too_few` is a
refresh that came with fewer rows than a full one. The first is about
timeliness, the second about completeness, and the codes keep them apart
without reading any message.

## Were the values right?

On the usable refreshes, each check measured its rows. Grouped by check, the
results say how each fared over the period:

<!-- skip: needs a Google Cloud project, credentials and the network -->
```python
query("""
SELECT check_id,
       COUNTIF(status = 'passed') AS passed,
       COUNTIF(status = 'failed') AS failed,
       COUNTIF(status = 'not_run') AS not_run,
       SUM(failing) AS failing_rows,
       SUM(skipped) AS skipped_rows
FROM check_results
GROUP BY check_id
ORDER BY check_id
""")
```

```text
| check_id      | passed | failed | not_run | failing_rows | skipped_rows |
|---------------|--------|--------|---------|--------------|--------------|
| between:rank  | 10     | 0      | 9       | 0            | 0            |
| between:score | 10     | 0      | 9       | 0            | 12573995     |
| not_null:term | 10     | 0      | 9       | 0            | 0            |
```

No value broke a rule on the usable days. But `between:score` skipped
12,573,995 rows, nine in ten of the rows it applied to: their score is
missing. `Between` judges the values that are there, and skips a missing
one, so a column that is mostly empty passes. Whether that is right is a
question for the data's owner; if a score must be there, a
`NotNull("score", mostly=...)` check says how much may be missing. A check
that did not run measured nothing, which the next question looks into.

## What did nobody check?

A check that did not run says what stopped it, and the delivery definition
says which columns are expected, while `check_columns` says which columns
the checks read:

<!-- skip: needs a Google Cloud project, credentials and the network -->
```python
query("""
SELECT stopped_by, COUNT(DISTINCT run_id) AS runs
FROM check_results
WHERE status = 'not_run'
GROUP BY stopped_by
""")
query("""
SELECT column_name
FROM expected_columns
WHERE column_name NOT IN (SELECT column_name FROM check_columns)
ORDER BY ordinal_position
""")
```

```text
| stopped_by   | runs |
|--------------|------|
| availability | 4    |
| rows         | 5    |
| column_name  |
|--------------|
| refresh_date |
| dma_name     |
| dma_id       |
| week         |
```

On the days a refresh was missing or short, no value was checked, so those
days' values are unknown, not good. And four of the seven columns have no
check at all: a missing metro area or a wrong week would go unnoticed.

## How reliable were the refreshes, week by week?

The calendar of expected refreshes is the team's: here, one every day. In
BigQuery it can be generated in the query. A day whose run did not pass
counts as not usable:

<!-- skip: needs a Google Cloud project, credentials and the network -->
```python
query("""
WITH calendar AS (
    SELECT CONCAT('refresh_date=', CAST(day AS STRING)) AS delivery_key,
           EXTRACT(ISOWEEK FROM day) AS week
    FROM UNNEST(GENERATE_DATE_ARRAY('2026-11-02', '2026-11-20')) AS day)
SELECT c.week, COUNT(*) AS due, COUNTIF(r.status = 'passed') AS passed,
       ROUND(COUNTIF(r.status = 'passed') / COUNT(*), 2) AS share
FROM calendar AS c
LEFT JOIN runs AS r USING (delivery_key)
GROUP BY c.week
ORDER BY c.week
""")
```

```text
| week | due | passed | share |
|------|-----|--------|-------|
| 45   | 7   | 7      | 1.00  |
| 46   | 7   | 3      | 0.43  |
| 47   | 5   | 0      | 0.00  |
```

Each day had one run here. A team whose scheduler retries would take each
delivery's first run, as [analysing records](analysis.md#was-each-delivery-there-when-it-was-due)
shows.

## What did each run cost?

Each record names the jobs BigQuery ran for it, in `engine_jobs`, by their
job IDs. Joined with BigQuery's own job history, they say what each run
billed:

<!-- skip: needs a Google Cloud project, credentials and the network -->
```python
query("""
SELECT e.delivery_key, COUNT(*) AS jobs,
       CAST(SUM(j.total_bytes_billed) / POW(1024, 2) AS INT64) AS mib_billed
FROM engine_jobs AS e
JOIN `region-us`.INFORMATION_SCHEMA.JOBS_BY_USER AS j ON j.job_id = e.job_id
GROUP BY e.delivery_key
ORDER BY e.delivery_key
""")
```

```text
| delivery_key            | jobs | mib_billed |
|-------------------------|------|------------|
| refresh_date=2026-11-02 | 3    | 60         |
| refresh_date=2026-11-03 | 3    | 62         |
| refresh_date=2026-11-04 | 3    | 61         |
| refresh_date=2026-11-05 | 3    | 53         |
| refresh_date=2026-11-06 | 3    | 64         |
| refresh_date=2026-11-07 | 3    | 60         |
| refresh_date=2026-11-08 | 3    | 60         |
| refresh_date=2026-11-09 | 3    | 56         |
| refresh_date=2026-11-10 | 3    | 60         |
| refresh_date=2026-11-11 | 3    | 58         |
| refresh_date=2026-11-12 | 2    | 10         |
| refresh_date=2026-11-13 | 2    | 0          |
| refresh_date=2026-11-14 | 2    | 10         |
| refresh_date=2026-11-15 | 2    | 0          |
| refresh_date=2026-11-16 | 2    | 0          |
| refresh_date=2026-11-17 | 2    | 10         |
| refresh_date=2026-11-18 | 2    | 10         |
| refresh_date=2026-11-19 | 2    | 0          |
| refresh_date=2026-11-20 | 2    | 10         |
```

A usable day ran three jobs: one for the server's time, one to count the
delivery's rows, and one for all the checks, which reads the columns they
use. A short day ran two, since no check runs on a delivery that is not
usable, and billed the 10 MiB minimum for counting its rows. A day with no
refresh billed nothing: BigQuery pruned every partition, so the count read
no bytes. The same join gives each job's slots, duration and error, for a
run that was slow or failed.
