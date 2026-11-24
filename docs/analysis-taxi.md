# A year of records

<!-- live -->

Each run gives a record. Kept month after month, the records answer the
questions a team asks about the data it depends on: did each delivery arrive
when it was due, could it be used, which checks cover what, and is the data
getting better or worse. This page checks a real feed for fifteen months,
turns the records into tables with `qa.records.to_tables()`, and answers
twelve such questions with SQL, showing each query, its result, and how to
read it.

Everything here is real: the data, and what happened to it. Where a question
finds nothing, because nothing of that kind happened, the page says so and
shows the query anyway. [Analysing records](analysis.md) works through a
made-up history, built so that every kind of failure happens at least once.

The queries run on Polars SQL, which comes with Quollara, so the page runs
as it is. [In Snowflake](analysis-snowflake.md) and
[in BigQuery](analysis-bigquery.md) answer the same questions in those
warehouses, with the checks computed there too.

## The team and its data

New York City's Taxi and Limousine Commission (TLC) publishes the green taxi
trips of each month as a Parquet file, the data of
[your first real run](getting-started.md). A team relies on three things,
each checked once a month by its own suite:

- `tlc_green_trips`, the TLC's file for the month. It must be there, with the
  twenty columns the team agreed on, and its trips must pass three checks:
  most have a passenger count, almost no fare is negative, and almost no trip
  is recorded twice.
- `green_trips_table`, the team's own table, into which it loads every month
  with a `month` column. Each month's rows must be there, and pass the same
  checks.
- `taxi_zones`, the TLC's list of the 265 zones that trips start and end in.

The checks tolerate a little, with `mostly=`, so they pass in an ordinary
month; a check that passes still records how many rows failed it. When the
TLC added a column in January 2025, the team agreed to it from February.
Each run is labeled with the month it was for, and each record is kept, as a
pipeline would keep it. The fifteen months, January 2024 to March 2025, are
about 20 megabytes:

```python
import io
from datetime import date
from urllib.request import urlopen

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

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

# The team's table: every month, with a month column. Here it is in memory.
loaded = []
for month in months:
    url = f"{TLC}/trip-data/green_tripdata_{month:%Y-%m}.parquet"
    rows = pq.read_table(io.BytesIO(urlopen(url).read()))
    loaded.append(rows.append_column("month", pa.array([month] * rows.num_rows)))
green_trips = qa.sources.InMemory(
    pa.concat_tables(loaded, promote_options="default"), name="green_trips"
)

records = []
for month in months:
    labels = {"month": f"{month:%Y-%m}"}
    for suite in (tlc_file(month), team_table(green_trips, month), zones()):
        result = qa.run(suite, runtime=PolarsRuntime(), labels=labels)
        records.append(result.to_dict())
print(len(records), "records")
```

```text
45 records
```

## The tables

`qa.records.to_tables()` splits the records into tables. `runs` has one row
per run. The facts have one row per thing a run saw or decided:
`delivery_steps`, `check_results`, `source_files` and `schema_mismatches`,
each with its run's `run_id`. The dimensions describe what was declared,
once per version: `check_columns` lists the columns each check reads, and
`expected_columns` those each delivery agreed on.
[Records as tables](records.md#records-as-tables) describes every table.

The month is a label, kept as JSON text in `runs.labels`. Polars SQL has no
JSON functions, so the month is read out once, into `run_months`, a copy of
`runs` with a `month` column; the queries use it to say which month each run
was for. Polars then prints each result as a plain table, every row of it:

```python
tables = qa.records.to_tables(records)
frames = {name: pl.from_arrow(table) for name, table in tables.items()}
frames["run_months"] = frames["runs"].with_columns(
    month=pl.col("labels").str.json_path_match("$.month")
)
sql = pl.SQLContext(frames)
pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
    tbl_rows=-1,
    tbl_width_chars=120,
    fmt_str_lengths=80,
)


def query(text: str) -> None:
    print(sql.execute(text, eager=True))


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

Quollara keeps no calendar: the team decides when a month is due. Say the
TLC's file for a month is due eight weeks after the month ends. For a file
over HTTPS, `source_files.modified_at` is when the TLC last wrote it, the
server's `Last-Modified`:

```python
query("""
SELECT month, published, due, published <= due AS on_time
FROM (
    SELECT r.month, CAST(f.modified_at AS DATE) AS published,
        CAST(r.month || '-01' AS DATE) + INTERVAL '1 month' + INTERVAL '56 days'
            AS due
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

Every month of 2024 was published on time, about seven weeks after it ended.
January 2025 was not: the TLC wrote it on 23 April, the same day as February,
25 days after it was due. These runs were made after the fact; a team that
runs on the due date sees a missing file that day instead, as a failed
`availability` step.

## 2. Was each month as agreed?

The schema step compares a delivery's columns with the agreed ones. Over all
runs that reached it:

```python
query("""
SELECT r.suite, COUNT(*) AS runs,
    SUM(CASE WHEN s.status = 'failed' THEN 1 ELSE 0 END) AS not_as_agreed
FROM delivery_steps s JOIN run_months r USING (run_id)
WHERE s.step = 'expected_schema' AND s.status <> 'not_run'
GROUP BY r.suite
""")
```

```text
| suite           | runs | not_as_agreed |
|-----------------|------|---------------|
| tlc_green_trips | 15   | 1             |
```

Only the TLC's file has an agreed schema here, and one of its fifteen months
was not as agreed. Each way the columns differed is a row of
`schema_mismatches`:

```python
query("""
SELECT r.month, m.kind, m.column_name, m.observed, m.message
FROM schema_mismatches m JOIN run_months r USING (run_id)
""")
```

```text
| month   | kind         | column_name        | observed | message                         |
|---------|--------------|--------------------|----------|---------------------------------|
| 2025-01 | column_extra | cbd_congestion_fee | double   | extra column cbd_congestion_fee |
```

From January 2025, the TLC's files have a twenty-first column,
`cbd_congestion_fee`, for the congestion pricing that started in Manhattan
that month.

## 3. When was it usable again?

The month that was not as agreed, and the months around it:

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

From February 2025 the file passed again, under a new `delivery_version`,
shown here by its first twelve characters, as reports show it:
the team agreed to the new column, which changed the delivery's definition.
A new version shows that it passed because the agreement changed, not
because the file did. January 2025 itself was never usable as agreed.

## 4. Could every delivery be read?

A delivery that is there but cannot be read, such as a file cut short, fails
the `readable` step, with the reason:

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
[Analysing records](analysis.md#why-could-a-delivery-not-be-used) shows what
it holds when a file cannot be read.

## 5. Which asset was missing most often?

A delivery that is not there fails the `availability` step:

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

None was ever missing when the team looked. Across many assets, this is
the query that ranks them.

## 6. Where in the chain did it break?

The TLC's file comes first, and the team's table is loaded from it. Side by
side, the months where either did not pass:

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

In January 2025 the TLC's file was not as agreed, but the team's table
loaded it anyway, and its checks passed. The loader did not wait for the
file's check, so the table holds a month the team had not agreed to. A
pipeline that loads only the months whose file passed would have stopped
there.

## 7. Is each asset healthy now?

A dashboard shows each asset's latest run: green if it passed, red
otherwise:

```python
query("""
SELECT suite, month, status, delivery_status
FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY suite ORDER BY month DESC) AS newest
    FROM run_months)
WHERE newest = 1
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

All three are green for March 2025. A red one would show its symptom from
`delivery_steps` or `check_results`, as questions 2 and 9 do.

## 8. Which checks cover a column?

`check_columns` lists the columns each check reads. Here every asset's
checks, and their columns:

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

So when someone asks "does a check cover the trip distance?", the answer is
no: no check reads `trip_distance`.

## 9. How often did a check fail, and by how much?

`check_results` keeps each check's counts in every run, whether it passed or
not, and its message says what the values were. The negative fares of the
TLC's file, month by month:

```python
query("""
SELECT r.month, c.status, c.failing, c.message
FROM check_results c JOIN run_months r USING (run_id)
WHERE r.suite = 'tlc_green_trips' AND c.check_id = 'between:fare_amount'
ORDER BY r.month
""")
```

```text
| month   | status  | failing | message                                                             |
|---------|---------|---------|---------------------------------------------------------------------|
| 2024-01 | passed  | 182     | 182 of 56551 values are below 0; values range from -70.0 to 1422.6  |
| 2024-02 | passed  | 172     | 172 of 53577 values are below 0; values range from -85.0 to 955.7   |
| 2024-03 | passed  | 196     | 196 of 57457 values are below 0; values range from -295.08 to 841.6 |
| 2024-04 | passed  | 213     | 213 of 56471 values are below 0; values range from -450.0 to 578.4  |
| 2024-05 | passed  | 222     | 222 of 61003 values are below 0; values range from -85.0 to 829.0   |
| 2024-06 | passed  | 184     | 184 of 54748 values are below 0; values range from -160.0 to 472.7  |
| 2024-07 | passed  | 177     | 177 of 51837 values are below 0; values range from -120.0 to 780.7  |
| 2024-08 | passed  | 185     | 185 of 51771 values are below 0; values range from -125.0 to 703.0  |
| 2024-09 | passed  | 157     | 157 of 54440 values are below 0; values range from -250.0 to 745.0  |
| 2024-10 | passed  | 147     | 147 of 56147 values are below 0; values range from -120.0 to 537.8  |
| 2024-11 | passed  | 144     | 144 of 52222 values are below 0; values range from -130.0 to 800.0  |
| 2024-12 | passed  | 165     | 165 of 53994 values are below 0; values range from -250.08 to 705.1 |
| 2025-01 | not_run | null    | the delivery is not as expected                                     |
| 2025-02 | passed  | 162     | 162 of 46621 values are below 0; values range from -70.0 to 633.7   |
| 2025-03 | passed  | 155     | 155 of 51539 values are below 0; values range from -470.6 to 470.6  |
```

The check passed every month it ran, within its tolerance, but between 144
and 222 fares a month were negative, as low as -470.60. A check that passes
within its tolerance still says how much it tolerated. In January 2025 it
did not run, as question 11 shows.

## 10. Did a relaxed rule hide a problem?

Each check's definition has a version. A check relaxed during the year, such
as a tolerance lowered from 99% to 90%, would have two versions, and the
months before and after could be compared under each:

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

No check changed during these fifteen months, so the result is empty.
[Analysing records](analysis.md#did-a-check-get-worse-over-time) shows a
rule relaxed mid-way, and what it hid.

## 11. What did nobody check?

Two kinds of blind spot. First, checks that did not decide, and what stopped
them:

```python
query("""
SELECT r.suite, r.month, c.check_id, c.status, c.stopped_by
FROM check_results c JOIN run_months r USING (run_id)
WHERE c.status IN ('not_run', 'error')
ORDER BY r.suite, r.month
""")
```

```text
| suite           | month   | check_id                 | status  | stopped_by      |
|-----------------|---------|--------------------------|---------|-----------------|
| tlc_green_trips | 2025-01 | not_null:passenger_count | not_run | expected_schema |
| tlc_green_trips | 2025-01 | between:fare_amount      | not_run | expected_schema |
| tlc_green_trips | 2025-01 | one_record_per_trip      | not_run | expected_schema |
```

The TLC's file for January 2025 was not as agreed, so its checks did not run
on it. Second, agreed columns that no check reads, from the latest agreement:

```python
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

Fourteen of the twenty-one agreed columns are read by no check, among them
every amount but the fare.

## 12. Was the same content delivered again?

Every file a run read keeps its SHA-256 in `source_files`. A fingerprint seen
in more than one run is the same content, delivered again:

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

The zone list was the same file in all fifteen months, which is what a list
that rarely changes should be. Each month's trip file is different. For a
feed that should be new every time, the same fingerprint twice would mean an
old file sent as a new one.

## What the records decide, and what the team decides

The records keep what each run saw and decided: which delivery, whether it
was usable and why not, when it was written, its fingerprint, and every
check's counts. When a month is due, whether a loader should wait for a
check, which tolerance is right and which column deserves a check are the
team's to decide, from those facts.
