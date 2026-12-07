# Report in BigQuery

<!-- live -->
<!-- service: bigquery -->

The records of a team's runs grow with every run, and the questions about
them come from people who work in the team's warehouse. This page loads the
quarter of [The data incident loop](README.md) into BigQuery, adds the team's
own data, and answers the data owner's questions of the [Report](report.md)
in GoogleSQL. The answers are the same as on the Report page.

Install the extra for BigQuery, sign in, and set the project, as in
[BigQuery](../sources/bigquery.md#use-the-application-default-credentials).
The identity needs the roles BigQuery Job User on the project and BigQuery
Data Editor on the dataset. Loading tables is free, and each query of this
page bills at most 100 MiB.

## Load the records

Run the quarter, and turn its records into tables:

```python
import io
import os

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq
from google.cloud import bigquery

import quollara as qa

import green_trips
import quarter

quarter.replay_quarter()
tables = qa.records.to_tables(green_trips.saved_records())
```

Load each table into a dataset with a load job. A load job writes the
table from a Parquet file, and keeps each column's type:

```python
project = os.environ["GOOGLE_CLOUD_PROJECT"]
dataset = f"{project}.quollara_incident_loop"
client = bigquery.Client(project=project, location="US")
client.create_dataset(dataset, exists_ok=True)


def load(name: str, table: pa.Table) -> None:
    """Loads an Arrow table into the dataset, in place of what it held."""
    data = io.BytesIO()
    pq.write_table(table, data)
    data.seek(0)
    settings = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    )
    table_id = f"{dataset}.{name}"
    job = client.load_table_from_file(data, table_id, job_config=settings)
    job.result()


for name in ("runs", "delivery_steps", "check_results", "source_files"):
    load(name, tables[name])
    rows = client.get_table(f"{dataset}.{name}").num_rows
    print(f"{name + ':':<16}{rows} rows")
```

```text
runs:           191 rows
delivery_steps: 671 rows
check_results:  887 rows
source_files:   188 rows
```

In production, the team appends the records of each day's runs. The tables'
keys make each load safe to repeat: see [Loading the tables into a
warehouse](../record-tables.md#loading-the-tables-into-a-warehouse).

## Add the team's own data

The queries of this page run in the dataset, and none may bill more than
100 MiB. The function `query` prints each answer, and counts the bytes that
BigQuery billed:

```python
settings = bigquery.QueryJobConfig(
    default_dataset=dataset,
    maximum_bytes_billed=100 * 1024**2,
)
billed = []
pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
    tbl_rows=-1,
    tbl_width_chars=120,
    fmt_str_lengths=60,
)


def run(text: str) -> bigquery.QueryJob:
    """Runs a statement in the dataset, and counts the bytes it billed."""
    job = client.query(text, job_config=settings)
    job.result()
    billed.append(job.total_bytes_billed or 0)
    return job


def query(text: str) -> None:
    """Prints the answer of a query."""
    print(pl.from_arrow(run(text).to_arrow()))
```

The calendar of the deliveries that the team expects is a table of the
warehouse, made from the dates of the quarter:

```python
run("""
CREATE OR REPLACE TABLE calendar AS
SELECT
    CONCAT('file_date=', CAST(day AS STRING)) AS delivery_key,
    day AS file_date,
    FORMAT_DATE('%Y-%m', day) AS month,
    TIMESTAMP(DATETIME(DATE_ADD(day, INTERVAL 1 DAY), TIME(6, 0, 0))) AS file_due_at,
    TIMESTAMP(DATETIME(DATE_ADD(day, INTERVAL 1 DAY), TIME(7, 0, 0))) AS usable_due_at
FROM UNNEST(GENERATE_DATE_ARRAY('2024-12-01', '2025-02-28')) AS day
""")
query("SELECT * FROM calendar WHERE file_date = '2025-01-01'")
```

```text
| delivery_key         | file_date  | month   | file_due_at             | usable_due_at           |
|----------------------|------------|---------|-------------------------|-------------------------|
| file_date=2025-01-01 | 2025-01-01 | 2025-01 | 2025-01-02 06:00:00 UTC | 2025-01-02 07:00:00 UTC |
```

## Did the producer keep the data contract?

The question and its meaning are those of the
[Report](report.md#did-the-producer-keep-the-data-contract):

```python
query("""
SELECT c.month, COUNT(*) AS due,
       COUNTIF(w.written_at <= c.file_due_at) AS on_time,
       COUNTIF(w.written_at > c.file_due_at) AS late,
       COUNTIF(b.step = 'readable') AS unreadable,
       COUNTIF(b.step = 'expected_schema') AS columns
FROM calendar c
LEFT JOIN (
    SELECT delivery_key, MIN(modified_at) AS written_at
    FROM source_files WHERE suite = 'green_trips_landing'
    GROUP BY delivery_key
) w USING (delivery_key)
LEFT JOIN (
    SELECT DISTINCT delivery_key, step
    FROM delivery_steps
    WHERE suite = 'green_trips_landing' AND status = 'failed'
        AND step IN ('readable', 'expected_schema')
) b USING (delivery_key)
GROUP BY c.month
ORDER BY c.month
""")
```

```text
| month   | due | on_time | late | unreadable | columns |
|---------|-----|---------|------|------------|---------|
| 2024-12 | 31  | 30      | 1    | 1          | 0       |
| 2025-01 | 31  | 31      | 0    | 0          | 2       |
| 2025-02 | 28  | 28      | 0    | 0          | 0       |
```

## Were the trips usable when the consumers needed them?

The table `usable` holds the time when each delivery's lake check first
passed:

```python
run("""
CREATE OR REPLACE TABLE usable AS
SELECT c.delivery_key, c.file_date, c.month, c.usable_due_at,
       MIN(r.finished_at) AS usable_at
FROM calendar c
LEFT JOIN runs r
    ON r.delivery_key = c.delivery_key
    AND r.suite = 'green_trips_lake'
    AND r.status = 'passed'
GROUP BY c.delivery_key, c.file_date, c.month, c.usable_due_at
""")
query("""
SELECT month, COUNT(*) AS due,
       COUNTIF(usable_at <= usable_due_at) AS on_time,
       ROUND(100 * COUNTIF(usable_at <= usable_due_at) / COUNT(*), 1) AS on_time_pct
FROM usable
GROUP BY month
ORDER BY month
""")
```

```text
| month   | due | on_time | on_time_pct |
|---------|-----|---------|-------------|
| 2024-12 | 31  | 29      | 93.5        |
| 2025-01 | 31  | 28      | 90.3        |
| 2025-02 | 28  | 23      | 82.1        |
```

## Why was a delivery late, and on whose side?

The labels of a run are JSON text, which `JSON_VALUE` reads:

```python
query("""
WITH failures AS (
    SELECT r.delivery_key, r.started_at,
           JSON_VALUE(r.labels, '$.task_id') AS task_id,
           COALESCE(CONCAT(s.step, ': ', s.reason), c.check_id) AS broken
    FROM runs r
    LEFT JOIN delivery_steps s ON s.run_id = r.run_id AND s.status = 'failed'
    LEFT JOIN check_results c ON c.run_id = r.run_id AND c.status = 'failed'
    WHERE r.status = 'failed'
)
SELECT u.file_date,
       TIMESTAMP_DIFF(u.usable_at, u.usable_due_at, MINUTE) AS minutes_late,
       COALESCE(f.task_id, 'none') AS failed_task,
       COALESCE(f.broken, 'no check ran by 07:00') AS broken
FROM usable u
LEFT JOIN failures f
    ON f.delivery_key = u.delivery_key
QUALIFY ROW_NUMBER() OVER (PARTITION BY u.delivery_key ORDER BY f.started_at) = 1
    AND u.usable_at > u.usable_due_at
ORDER BY u.file_date
""")
```

```text
| file_date  | minutes_late | failed_task   | broken                            |
|------------|--------------|---------------|-----------------------------------|
| 2024-12-11 | 130          | check_landing | availability: file_missing        |
| 2024-12-18 | 250          | check_landing | readable: data_invalid            |
| 2025-01-01 | 1900         | check_landing | expected_schema: columns_mismatch |
| 2025-01-02 | 460          | check_landing | expected_schema: columns_mismatch |
| 2025-01-20 | 250          | none          | no check ran by 07:00             |
| 2025-02-05 | 460          | check_landing | not_null:passenger_count          |
| 2025-02-10 | 3065         | check_lake    | one_record_per_trip               |
| 2025-02-11 | 1625         | check_lake    | one_record_per_trip               |
| 2025-02-12 | 185          | check_lake    | one_record_per_trip               |
| 2025-02-20 | 340          | check_landing | trips_of_the_day                  |
```

## What the queries billed

```python
print(f"Queries:  {len(billed)}")
print(f"Billed:   {sum(billed) / 1024**2:.0f} MiB")
```

```text
Queries:  6
Billed:   110 MiB
```

BigQuery bills at least 10 MiB for each table that a query reads, however
small the table is. The records of a quarter are far smaller than that, so
the minimum sets the bill.

## Clean up

Delete the dataset when you no longer need it:

```python
client.delete_dataset(dataset, delete_contents=True)
```
