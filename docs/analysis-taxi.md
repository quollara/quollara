# A year of records

<!-- live -->

Each run gives a record. Kept month after month, the records answer the
questions a team asks about a feed it depends on: did every month arrive as
agreed, why one could not be used, when each one was published, and whether
the data got better or worse. This page checks a real feed for thirteen
months, turns the records into tables with `qa.records.to_tables()`, and
answers each question with SQL, showing the query, its result, and how to
read it.

The feed is the green taxi trips that New York City's Taxi and Limousine
Commission (TLC) publishes, one Parquet file a month, the data of
[your first real run](getting-started.md). The page reads every month of
2024 and January 2025, about 17 megabytes. The queries run on Polars SQL,
which comes with Quollara; the tables are plain Arrow tables, so the same
queries run in DuckDB or a warehouse with small changes.
[Analysing records](analysis.md) does the same on a history built on the
spot, with the failures real feeds have less often.

## A year of runs

The team checks each month when it is published. The delivery must be the
agreed twenty columns. The checks tolerate a little: up to a tenth of trips
may lack a passenger count, and up to one in a hundred may have a negative
fare or repeat another trip. A check that passes within its tolerance still
records how many rows failed it, so the records show the trend. Each run is
saved as its record, as a pipeline would store it:

```python
from datetime import date

import polars as pl
import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

TLC = "https://d37ci6vzurychx.cloudfront.net/trip-data"
AGREED_COLUMNS = qa.Schema(
    [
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
)
TRIP = [
    "VendorID",
    "lpep_pickup_datetime",
    "lpep_dropoff_datetime",
    "PULocationID",
    "DOLocationID",
]


def monthly_trips(month: date) -> qa.Suite:
    return qa.Suite(
        "green_taxi_trips",
        dataset=qa.sources.File(
            f"{TLC}/green_tripdata_{month:%Y-%m}.parquet", name=f"{month:%Y-%m}"
        ),
        delivery=qa.Delivery(
            availability=qa.delivery.File(), expected_schema=AGREED_COLUMNS
        ),
        checks=[
            qa.rules.NotNull("passenger_count", mostly=0.9),
            qa.rules.Between("fare_amount", 0, None, mostly=0.99),
            qa.rules.Unique(TRIP, name="one_record_per_trip", mostly=0.99),
        ],
    )


months = [date(2024, month, 1) for month in range(1, 13)] + [date(2025, 1, 1)]
records = [
    qa.run(monthly_trips(month), runtime=PolarsRuntime()).to_dict()
    for month in months
]
print(len(records), "records")
```

```text
13 records
```

Each source is named after its month, such as `2024-01`, so the records say
which month each run checked.

## The tables

`qa.records.to_tables()` splits the records into tables. `runs` has one row
per run, with its source and its delivery. The facts have one row per thing a
run saw or decided, such as `delivery_steps`, `check_results`,
`source_files` and `schema_mismatches`, and each repeats its run's `run_id`.
[Records as tables](records.md#records-as-tables) describes each table.

Here each table becomes a Polars SQL table, and Polars prints results as
plain tables, every row of them:

```python
tables = qa.records.to_tables(records)
sql = pl.SQLContext({name: pl.from_arrow(table) for name, table in tables.items()})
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


query("SELECT COUNT(*) AS runs, SUM(delivery_rows) AS trips FROM runs")
```

```text
| runs | trips  |
|------|--------|
| 13   | 708544 |
```

## Did every month arrive as agreed?

Each run's row in `runs` holds its source's name, its delivery's status, the
rows it held, and the run's status:

```python
query("""
SELECT dataset AS month, delivery_status, delivery_rows, status
FROM runs
ORDER BY month
""")
```

```text
| month   | delivery_status | delivery_rows | status |
|---------|-----------------|---------------|--------|
| 2024-01 | passed          | 56551         | passed |
| 2024-02 | passed          | 53577         | passed |
| 2024-03 | passed          | 57457         | passed |
| 2024-04 | passed          | 56471         | passed |
| 2024-05 | passed          | 61003         | passed |
| 2024-06 | passed          | 54748         | passed |
| 2024-07 | passed          | 51837         | passed |
| 2024-08 | passed          | 51771         | passed |
| 2024-09 | passed          | 54440         | passed |
| 2024-10 | passed          | 56147         | passed |
| 2024-11 | passed          | 52222         | passed |
| 2024-12 | passed          | 53994         | passed |
| 2025-01 | failed          | 48326         | failed |
```

`delivery_status` says whether the month's file was usable: there, readable,
with the agreed columns and at least one row. `status` is the run's, after
the checks too. Every month of 2024 arrived as agreed, with 51,771 to 61,003
trips, and passed its checks. January 2025 was there and readable, but not
usable.

## Why could January 2025 not be used?

Each step of a delivery is a row of `delivery_steps`. The steps that did not
pass say why, with a reason code, and each way the columns differed from the
agreed ones is a row of `schema_mismatches`:

```python
query("""
SELECT r.dataset AS month, s.step, s.status, s.reason, s.message
FROM delivery_steps s JOIN runs r USING (run_id)
WHERE s.status <> 'passed'
ORDER BY month
""")
query("""
SELECT r.dataset AS month, m.kind, m.column_name, m.observed
FROM schema_mismatches m JOIN runs r USING (run_id)
""")
```

```text
| month   | step            | status  | reason         | message                         |
|---------|-----------------|---------|----------------|---------------------------------|
| 2025-01 | expected_schema | failed  | columns_differ | extra column cbd_congestion_fee |
| 2025-01 | rows            | not_run | null           | the delivery is not as expected |
| month   | kind         | column_name        | observed |
|---------|--------------|--------------------|----------|
| 2025-01 | column_extra | cbd_congestion_fee | double   |
```

From January 2025 the TLC's files have a twenty-first column,
`cbd_congestion_fee`, for the congestion pricing that started in Manhattan
that month. The schema step failed with `columns_differ`, and the step after
it did not run. The `reasons` table gives each code its meaning, so a report
over many feeds can count failures by reason.

## What did the checks not decide?

A delivery that is not as agreed stops the run before its checks, so they
did not run on January 2025's trips:

```python
query("""
SELECT r.dataset AS month, c.check_id, c.status, c.stopped_by
FROM check_results c JOIN runs r USING (run_id)
WHERE c.status = 'not_run'
""")
```

```text
| month   | check_id                 | status  | stopped_by      |
|---------|--------------------------|---------|-----------------|
| 2025-01 | not_null:passenger_count | not_run | expected_schema |
| 2025-01 | between:fare_amount      | not_run | expected_schema |
| 2025-01 | one_record_per_trip      | not_run | expected_schema |
```

`stopped_by` says what stopped each check: the delivery. Until the team
agrees to the new column, January 2025's 48,326 trips have not been checked,
and the records say so rather than leave a gap.

## When was each month published?

`source_files` keeps each file a run read: where it was, its size, when it
was last written and its fingerprint. For a file over HTTPS, the time it was
last written is the server's `Last-Modified`:

```python
query("""
SELECT r.dataset AS month, f.modified_at, f.size
FROM source_files f JOIN runs r USING (run_id)
ORDER BY month
""")
```

```text
| month   | modified_at             | size    |
|---------|-------------------------|---------|
| 2024-01 | 2024-03-21 15:35:45 UTC | 1362284 |
| 2024-02 | 2024-04-19 18:22:44 UTC | 1283805 |
| 2024-03 | 2024-05-22 19:27:44 UTC | 1372372 |
| 2024-04 | 2024-06-20 20:30:18 UTC | 1346502 |
| 2024-05 | 2024-07-18 18:35:20 UTC | 1453912 |
| 2024-06 | 2024-08-20 14:01:56 UTC | 1326194 |
| 2024-07 | 2024-09-18 13:53:39 UTC | 1250973 |
| 2024-08 | 2024-10-23 18:45:27 UTC | 1267079 |
| 2024-09 | 2024-11-20 21:37:40 UTC | 1326186 |
| 2024-10 | 2024-12-18 21:21:22 UTC | 1353731 |
| 2024-11 | 2025-01-17 20:03:42 UTC | 1264688 |
| 2024-12 | 2025-02-21 21:29:12 UTC | 1312306 |
| 2025-01 | 2025-04-23 16:31:56 UTC | 1178451 |
```

The TLC wrote each month of 2024 about seven weeks after the month ended,
and January 2025 about twelve weeks after. A team can turn that into its own
rule, such as "a month is due eight weeks after it ends", and the records
show each time a month came later. Each file's fingerprint is kept too, in
`sha256`, so a file the TLC rewrites later can be told from the one that was
checked.

## Did the data get better or worse?

`check_results` keeps each check's counts in every run, whether it passed
or not. One row per month, with each check's failing rows as a column:

```python
query("""
SELECT r.dataset AS month,
    MAX(CASE WHEN c.check_id = 'not_null:passenger_count' THEN c.failing END)
        AS no_passengers,
    MAX(CASE WHEN c.check_id = 'between:fare_amount' THEN c.failing END)
        AS negative_fares,
    MAX(CASE WHEN c.check_id = 'one_record_per_trip' THEN c.failing END)
        AS repeated_trips,
    MAX(r.delivery_rows) AS trips
FROM check_results c JOIN runs r USING (run_id)
GROUP BY r.dataset
ORDER BY month
""")
```

```text
| month   | no_passengers | negative_fares | repeated_trips | trips |
|---------|---------------|----------------|----------------|-------|
| 2024-01 | 3415          | 182            | 362            | 56551 |
| 2024-02 | 2928          | 172            | 344            | 53577 |
| 2024-03 | 2097          | 196            | 392            | 57457 |
| 2024-04 | 1988          | 213            | 428            | 56471 |
| 2024-05 | 1892          | 222            | 450            | 61003 |
| 2024-06 | 1899          | 184            | 360            | 54748 |
| 2024-07 | 1609          | 177            | 352            | 51837 |
| 2024-08 | 1584          | 185            | 364            | 51771 |
| 2024-09 | 1704          | 157            | 316            | 54440 |
| 2024-10 | 1645          | 147            | 308            | 56147 |
| 2024-11 | 1586          | 144            | 286            | 52222 |
| 2024-12 | 1981          | 165            | 332            | 53994 |
| 2025-01 | null          | null           | null           | 48326 |
```

Trips with no passenger count fell by more than half over the year, from
3,415 in January to about 1,600 a month from July to November, and rose
again to 1,981 in December. Negative
fares stayed between 144 and 222 a month. Repeated trips were about twice
the negative fares every month, which suggests the two are related; the
records hold counts, not rows, so they cannot say how.

## What are the repeated trips?

To see why, look at the rows. `qa.FailingRows` collects a check's failing
rows when a run asks for them. Here are the first four repeated trips of
January 2024, with their fares and totals:

```python
failures = qa.FailingRows(limit=4)
january = monthly_trips(date(2024, 1, 1))
qa.run(january, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check("one_record_per_trip").to_pylist():
    print(row["lpep_pickup_datetime"], row["fare_amount"], row["total_amount"])
```

```text
2024-01-01 07:54:11 -7.2 -8.7
2024-01-01 07:54:11 7.2 8.7
2024-01-01 08:56:36 -3.7 -5.2
2024-01-01 08:56:36 3.7 5.2
```

Each repeated trip is the same trip twice, once charged and once with its
fare and total reversed. In January, all 362 repeated trips come in such
pairs, whose fares and totals add up to zero, and 177 of the month's 182
negative fares are reversals in a pair, which is why the two checks fail
together. Whether reversals belong in the feed is for the team to
decide; the records showed where to look, and the rows showed what it was.

## What the records decide, and what the team decides

The records keep what each run saw and decided: which month, whether it was
usable and why not, when it was written, and every check's counts. What
counts as late, which trend is worth an alert, and whether a reversal is a
fault are the team's to decide, from those facts.
[Loading the tables into a warehouse](records.md#loading-the-tables-into-a-warehouse)
shows how to keep them next to the team's other data.
