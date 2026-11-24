# Analysing records in BigQuery

[A year of records](analysis-taxi.md) answers twelve questions about a real
feed from Quollara's records, with Polars SQL. This page does the same in
BigQuery, end to end: the team's table is checked inside BigQuery, the
records' tables are kept in BigQuery, and the questions are answered with
BigQuery SQL. The questions, and what each answer means, are explained on
that page; this one shows how they look in BigQuery, and where its SQL
differs.

The code needs a Google Cloud project with BigQuery,
`pip install "quollara[bigquery]"`, credentials, as with
`gcloud auth application-default login`, and the project's ID in
`GOOGLE_CLOUD_PROJECT`, so the docs tests do not run it. Its results were
captured from one run on 24 November 2026; the data does not change, so
another run finds the same.

## The team's table in BigQuery

The team loads every month of the TLC's green taxi trips into one table,
`quollara_docs.green_trips_monthly`, with the file's columns under their own
names and a `month` column, the first day of the month the rows came from.
The table is partitioned by `month`. It holds January 2024 to March 2025:
806,704 trips. How a team loads its tables is its own; Quollara checks them
where they are.

The suites are those of [a year of records](analysis-taxi.md): the TLC's
file each month, the team's table each month, and the TLC's zone list. The
file and the zone list are read with Polars. The table is checked inside
BigQuery, by `BigQueryRuntime()`: each month's run reads only that month's
partition, only the counts leave BigQuery, and `maximum_bytes_billed` caps
every job it runs.

<!-- skip: needs a Google Cloud project and credentials -->
```python
import os
from datetime import date

import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime
from quollara.runtimes.bigquery import BigQueryRuntime

TLC = "https://d37ci6vzurychx.cloudfront.net"
COLUMNS = [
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
AGREED = qa.Schema(COLUMNS)
AGREED_FROM_2025_02 = qa.Schema([*COLUMNS, ("cbd_congestion_fee", pa.float64())])
TRIP = [
    "VendorID",
    "lpep_pickup_datetime",
    "lpep_dropoff_datetime",
    "PULocationID",
    "DOLocationID",
]


def trip_checks() -> list:
    return [
        qa.rules.NotNull("passenger_count", mostly=0.9),
        qa.rules.Between("fare_amount", 0, None, mostly=0.99),
        qa.rules.Unique(TRIP, name="one_record_per_trip", mostly=0.99),
    ]


def tlc_file(month: date) -> qa.Suite:
    agreed = AGREED if month < date(2025, 2, 1) else AGREED_FROM_2025_02
    url = f"{TLC}/trip-data/green_tripdata_{month:%Y-%m}.parquet"
    return qa.Suite(
        "tlc_green_trips",
        dataset=qa.sources.File(url),
        delivery=qa.Delivery(availability=qa.delivery.File(), expected_schema=agreed),
        checks=trip_checks(),
    )


def team_table(table, month: date) -> qa.Suite:
    return qa.Suite(
        "green_trips_table",
        dataset=table,
        delivery=qa.Delivery(availability=qa.delivery.TablePartition(month=month)),
        checks=trip_checks(),
    )


def zones() -> qa.Suite:
    return qa.Suite(
        "taxi_zones",
        dataset=qa.sources.File(f"{TLC}/misc/taxi_zone_lookup.csv"),
        delivery=qa.Delivery(availability=qa.delivery.File()),
        checks=[qa.rules.Unique("LocationID"), qa.rules.NotNull("Zone")],
    )


months = [date(2024, m, 1) for m in range(1, 13)]
months += [date(2025, m, 1) for m in (1, 2, 3)]
project = os.environ["GOOGLE_CLOUD_PROJECT"]  # the project that runs the jobs
warehouse = qa.sources.BigQuery(
    project=project, location="US", maximum_bytes_billed=100 * 1024**2
)
green_trips = warehouse.table(f"{project}.quollara_docs.green_trips_monthly")

records = []
for month in months:
    labels = {"month": f"{month:%Y-%m}"}
    runs = [
        (tlc_file(month), PolarsRuntime()),
        (team_table(green_trips, month), BigQueryRuntime()),
        (zones(), PolarsRuntime()),
    ]
    for suite, runtime in runs:
        result = qa.run(suite, runtime=runtime, labels=labels)
        records.append(result.to_dict())
print(len(records), "records")
```

```text
45 records
```

## The records' tables in BigQuery

`qa.records.to_tables(records)` gives the records' tables, which the team
keeps in BigQuery beside its other data, appending each run's rows once.
Here they are in the dataset `quollara_docs`, under their own names, such as
`runs`, `delivery_steps` and `check_results`, with the same columns.
[Loading the tables into a warehouse](records.md#loading-the-tables-into-a-warehouse)
says how to key and partition them.

The queries run through the BigQuery client, with the dataset as the
default, so a query names its tables alone, and Polars prints each result as
a plain table. Each run's month is a label, kept as JSON text in
`runs.labels`; `JSON_VALUE` reads it, once, into a view, `run_months`. A
view names its tables in full, since the default dataset applies to queries,
not to what a view holds:

<!-- skip: needs a Google Cloud project and credentials -->
```python
import polars as pl
from google.cloud import bigquery

client = bigquery.Client(project=project, location="US")
config = bigquery.QueryJobConfig(
    default_dataset=f"{project}.quollara_docs",
    maximum_bytes_billed=100 * 1024**2,
)
client.query(f"""
CREATE OR REPLACE VIEW `{project}.quollara_docs.run_months` AS
SELECT *, JSON_VALUE(labels, '$.month') AS month
FROM `{project}.quollara_docs.runs`
""").result()
pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
    tbl_rows=-1,
    tbl_width_chars=120,
    fmt_str_lengths=80,
)


def query(text: str) -> None:
    result = client.query(text, job_config=config).to_arrow()
    print(pl.from_arrow(result))


query("SELECT suite, COUNT(*) AS runs FROM run_months GROUP BY suite ORDER BY suite")
```

```text
| suite             | runs |
|-------------------|------|
| green_trips_table | 15   |
| taxi_zones        | 15   |
| tlc_green_trips   | 15   |
```

## 1. Did each month arrive when it was due?

BigQuery adds to dates with `DATE_ADD`, and takes a timestamp's date with
`DATE`:

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT month, published, due, published <= due AS on_time
FROM (
    SELECT r.month, DATE(f.modified_at) AS published,
        DATE_ADD(DATE_ADD(CAST(r.month || '-01' AS DATE), INTERVAL 1 MONTH),
            INTERVAL 56 DAY) AS due
    FROM run_months r JOIN source_files f USING (run_id)
    WHERE r.suite = 'tlc_green_trips')
ORDER BY month
""")
```

```text
| month   | published  | due        | on_time |
|---------|------------|------------|---------|
| 2024-01 | 2024-03-21 | 2024-03-28 | true    |
| 2024-02 | 2024-04-19 | 2024-04-26 | true    |
| 2024-03 | 2024-05-22 | 2024-05-27 | true    |
| 2024-04 | 2024-06-20 | 2024-06-26 | true    |
| 2024-05 | 2024-07-18 | 2024-07-27 | true    |
| 2024-06 | 2024-08-20 | 2024-08-26 | true    |
| 2024-07 | 2024-09-18 | 2024-09-26 | true    |
| 2024-08 | 2024-10-23 | 2024-10-27 | true    |
| 2024-09 | 2024-11-20 | 2024-11-26 | true    |
| 2024-10 | 2024-12-18 | 2024-12-27 | true    |
| 2024-11 | 2025-01-17 | 2025-01-26 | true    |
| 2024-12 | 2025-02-21 | 2025-02-26 | true    |
| 2025-01 | 2025-04-23 | 2025-03-29 | false   |
| 2025-02 | 2025-04-23 | 2025-04-26 | true    |
| 2025-03 | 2025-05-21 | 2025-05-27 | true    |
```

January 2025 was published 25 days after it was due.

## 2. Was each month as agreed?

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT r.suite, COUNT(*) AS runs,
    SUM(CASE WHEN s.status = 'failed' THEN 1 ELSE 0 END) AS not_as_agreed
FROM delivery_steps s JOIN run_months r USING (run_id)
WHERE s.step = 'expected_schema' AND s.status <> 'not_run'
GROUP BY r.suite
""")
query("""
SELECT r.month, m.kind, m.column_name, m.observed, m.message
FROM schema_mismatches m JOIN run_months r USING (run_id)
""")
```

```text
| suite           | runs | not_as_agreed |
|-----------------|------|---------------|
| tlc_green_trips | 15   | 1             |
| month   | kind         | column_name        | observed | message                         |
|---------|--------------|--------------------|----------|---------------------------------|
| 2025-01 | column_extra | cbd_congestion_fee | double   | extra column cbd_congestion_fee |
```

## 3. When was it usable again?

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT month, delivery_status, status, SUBSTR(delivery_version, 1, 12) AS delivery
FROM run_months
WHERE suite = 'tlc_green_trips' AND month >= '2024-11'
ORDER BY month
""")
```

```text
| month   | delivery_status | status | delivery     |
|---------|-----------------|--------|--------------|
| 2024-11 | passed          | passed | 1f4d48f6fe6f |
| 2024-12 | passed          | passed | 1f4d48f6fe6f |
| 2025-01 | failed          | failed | 1f4d48f6fe6f |
| 2025-02 | passed          | passed | 060015362013 |
| 2025-03 | passed          | passed | 060015362013 |
```

## 4. Could every delivery be read?

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT r.suite, r.month, s.reason, s.message
FROM delivery_steps s JOIN run_months r USING (run_id)
WHERE s.step = 'readable' AND s.status = 'failed'
""")
```

```text
| suite | month | reason | message |
|-------|-------|--------|---------|
```

Every delivery could be read, so the result is empty.

## 5. Which asset was missing most often?

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT r.suite, COUNT(*) AS runs,
    SUM(CASE WHEN s.status = 'failed' THEN 1 ELSE 0 END) AS not_there
FROM delivery_steps s JOIN run_months r USING (run_id)
WHERE s.step = 'availability'
GROUP BY r.suite
ORDER BY not_there DESC, r.suite
""")
```

```text
| suite             | runs | not_there |
|-------------------|------|-----------|
| green_trips_table | 15   | 0         |
| taxi_zones        | 15   | 0         |
| tlc_green_trips   | 15   | 0         |
```

## 6. Where in the chain did it break?

The table checked inside BigQuery, beside the TLC's file read with Polars:

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT f.month, f.delivery_status AS tlc_file, t.delivery_status AS team_table,
    t.status AS team_table_checks
FROM run_months f JOIN run_months t ON f.month = t.month
WHERE f.suite = 'tlc_green_trips' AND t.suite = 'green_trips_table'
    AND (f.status <> 'passed' OR t.status <> 'passed')
""")
```

```text
| month   | tlc_file | team_table | team_table_checks |
|---------|----------|------------|-------------------|
| 2025-01 | failed   | passed     | passed            |
```

In January 2025 the TLC's file was not as agreed, but the team's table had
loaded it, and its checks passed in BigQuery.

## 7. Is each asset healthy now?

BigQuery's `QUALIFY` keeps the rows a window function selects, without a
subquery; BigQuery accepts it only beside a `WHERE`, `GROUP BY` or `HAVING`,
so the query adds `WHERE TRUE`:

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT suite, month, status, delivery_status
FROM run_months
WHERE TRUE
QUALIFY ROW_NUMBER() OVER (PARTITION BY suite ORDER BY month DESC) = 1
ORDER BY suite
""")
```

```text
| suite             | month   | status | delivery_status |
|-------------------|---------|--------|-----------------|
| green_trips_table | 2025-03 | passed | passed          |
| taxi_zones        | 2025-03 | passed | passed          |
| tlc_green_trips   | 2025-03 | passed | passed          |
```

## 8. Which checks cover a column?

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT DISTINCT c.suite, c.check_id, k.column_name
FROM check_results c JOIN check_columns k USING (check_version)
ORDER BY c.suite, c.check_id, k.column_name
""")
```

```text
| suite             | check_id                 | column_name           |
|-------------------|--------------------------|-----------------------|
| green_trips_table | between:fare_amount      | fare_amount           |
| green_trips_table | not_null:passenger_count | passenger_count       |
| green_trips_table | one_record_per_trip      | DOLocationID          |
| green_trips_table | one_record_per_trip      | PULocationID          |
| green_trips_table | one_record_per_trip      | VendorID              |
| green_trips_table | one_record_per_trip      | lpep_dropoff_datetime |
| green_trips_table | one_record_per_trip      | lpep_pickup_datetime  |
| taxi_zones        | not_null:Zone            | Zone                  |
| taxi_zones        | unique:LocationID        | LocationID            |
| tlc_green_trips   | between:fare_amount      | fare_amount           |
| tlc_green_trips   | not_null:passenger_count | passenger_count       |
| tlc_green_trips   | one_record_per_trip      | DOLocationID          |
| tlc_green_trips   | one_record_per_trip      | PULocationID          |
| tlc_green_trips   | one_record_per_trip      | VendorID              |
| tlc_green_trips   | one_record_per_trip      | lpep_dropoff_datetime |
| tlc_green_trips   | one_record_per_trip      | lpep_pickup_datetime  |
```

## 9. How often did a check fail, and by how much?

Here the counts come from the team's table, computed inside BigQuery, and
they agree with those Polars computed from the TLC's files on
[a year of records](analysis-taxi.md#9-how-often-did-a-check-fail-and-by-how-much):

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT r.month, c.status, c.failing, c.message
FROM check_results c JOIN run_months r USING (run_id)
WHERE r.suite = 'green_trips_table' AND c.check_id = 'between:fare_amount'
ORDER BY r.month
""")
```

```text
| month   | status | failing | message                                                             |
|---------|--------|---------|---------------------------------------------------------------------|
| 2024-01 | passed | 182     | 182 of 56551 values are below 0; values range from -70.0 to 1422.6  |
| 2024-02 | passed | 172     | 172 of 53577 values are below 0; values range from -85.0 to 955.7   |
| 2024-03 | passed | 196     | 196 of 57457 values are below 0; values range from -295.08 to 841.6 |
| 2024-04 | passed | 213     | 213 of 56471 values are below 0; values range from -450.0 to 578.4  |
| 2024-05 | passed | 222     | 222 of 61003 values are below 0; values range from -85.0 to 829.0   |
| 2024-06 | passed | 184     | 184 of 54748 values are below 0; values range from -160.0 to 472.7  |
| 2024-07 | passed | 177     | 177 of 51837 values are below 0; values range from -120.0 to 780.7  |
| 2024-08 | passed | 185     | 185 of 51771 values are below 0; values range from -125.0 to 703.0  |
| 2024-09 | passed | 157     | 157 of 54440 values are below 0; values range from -250.0 to 745.0  |
| 2024-10 | passed | 147     | 147 of 56147 values are below 0; values range from -120.0 to 537.8  |
| 2024-11 | passed | 144     | 144 of 52222 values are below 0; values range from -130.0 to 800.0  |
| 2024-12 | passed | 165     | 165 of 53994 values are below 0; values range from -250.08 to 705.1 |
| 2025-01 | passed | 150     | 150 of 48326 values are below 0; values range from -113.0 to 336.2  |
| 2025-02 | passed | 162     | 162 of 46621 values are below 0; values range from -70.0 to 633.7   |
| 2025-03 | passed | 155     | 155 of 51539 values are below 0; values range from -470.6 to 470.6  |
```

The table's check ran in January 2025 too, since the table had loaded that
month.

## 10. Did a relaxed rule hide a problem?

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT suite, check_id, COUNT(DISTINCT check_version) AS versions
FROM check_results
GROUP BY suite, check_id
HAVING COUNT(DISTINCT check_version) > 1
""")
```

```text
| suite | check_id | versions |
|-------|----------|----------|
```

No check changed, so the result is empty.

## 11. What did nobody check?

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT r.suite, r.month, c.check_id, c.status, c.stopped_by
FROM check_results c JOIN run_months r USING (run_id)
WHERE c.status IN ('not_run', 'error')
ORDER BY r.suite, r.month
""")
query("""
SELECT e.column_name
FROM expected_columns e
WHERE e.delivery_version IN (
        SELECT delivery_version FROM run_months
        WHERE suite = 'tlc_green_trips' AND month = '2025-03')
    AND e.column_name NOT IN (
        SELECT k.column_name
        FROM check_columns k JOIN check_results c USING (check_version)
        WHERE c.suite = 'tlc_green_trips')
ORDER BY e.ordinal_position
""")
```

```text
| suite           | month   | check_id                 | status  | stopped_by      |
|-----------------|---------|--------------------------|---------|-----------------|
| tlc_green_trips | 2025-01 | between:fare_amount      | not_run | expected_schema |
| tlc_green_trips | 2025-01 | not_null:passenger_count | not_run | expected_schema |
| tlc_green_trips | 2025-01 | one_record_per_trip      | not_run | expected_schema |
| column_name           |
|-----------------------|
| store_and_fwd_flag    |
| RatecodeID            |
| trip_distance         |
| extra                 |
| mta_tax               |
| tip_amount            |
| tolls_amount          |
| ehail_fee             |
| improvement_surcharge |
| total_amount          |
| payment_type          |
| trip_type             |
| congestion_surcharge  |
| cbd_congestion_fee    |
```

## 12. Was the same content delivered again?

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT r.suite, f.sha256, COUNT(*) AS runs, MIN(r.month) AS first_month,
    MAX(r.month) AS last_month
FROM source_files f JOIN run_months r USING (run_id)
GROUP BY r.suite, f.sha256
HAVING COUNT(*) > 1
""")
```

```text
| suite      | sha256                                                           | runs | first_month | last_month |
|------------|------------------------------------------------------------------|------|-------------|------------|
| taxi_zones | 1a99e105092230f8620f301edcca7f80d3080642ff404d28ed957d3fa222c8ed | 15   | 2024-01     | 2025-03    |
```

## What it costs

BigQuery bills each query by the bytes it reads, at least 10 MiB a query,
and `maximum_bytes_billed` refuses any job that would bill more than its
cap, before it bills anything. Here, checking the team's table took three
jobs a month, 45 in all, which billed 300 MiB: each month's run read only
its own partition, and only the columns its checks use. The view and the
questions billed 270 MiB more. Loading tables is free. All of it fits in
BigQuery's free tier of 1 TiB of queries a month, many times over.
