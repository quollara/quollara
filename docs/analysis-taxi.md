# A year of records

<!-- live -->

Each run gives a record. Kept month after month, the records answer the
questions a team asks about the data it depends on. This page checks a real
feed for fifteen months, turns the records into tables, and answers twelve
questions with SQL, from the basic ones about this month to those across
assets and definitions.

Everything here is real: the data, and what happened to it. Where a question
finds nothing, the page says so and shows the query anyway.
[Analysing records](analysis.md) works through a made-up history in which
every kind of failure happens. The queries run on Polars SQL, which comes
with Quollara; [in Snowflake](analysis-snowflake.md) and
[in BigQuery](analysis-bigquery.md) answer the same questions there.

## Where each check runs

New York City's Taxi and Limousine Commission (TLC) publishes the green taxi
trips of each month as a Parquet file, about eight weeks after the month
ends. A team relies on three things, each checked once a month:

| Asset | Lives in | Checked | Tells the team |
| --- | --- | --- | --- |
| `tlc_green_trips`, the TLC's file | the TLC's server | as it arrives, `File(month=...)` | whether the TLC delivered on time and as agreed |
| `green_trips_table`, the team's table | here, in memory | where it lives, `TablePartition(month=...)` | whether the team loaded the month well |
| `taxi_zones`, the TLC's zone list | the TLC's server | as it arrives, `File(month=...)` | whether the reference list is still there and sound |

A delivery is checked where it arrives. Every delivery is named by the month
it is for, so every run of January, whichever the asset, has the key
`month=2024-01-01`, and the questions join on it.

## The setup

The fifteen months are January 2024 to March 2025, about 20 megabytes. The
code is in short steps, each one idea.

The months, and where the TLC keeps them:

```python
import io
from datetime import date, datetime, timedelta
from urllib.request import urlopen

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq

import quollara as qa
from quollara.core.dataset import Dataset
from quollara.core.rule import Rule
from quollara.runtimes.polars import PolarsRuntime

TLC = "https://d37ci6vzurychx.cloudfront.net"
MONTHS = [date(2024, m, 1) for m in range(1, 13)] + [
    date(2025, m, 1) for m in (1, 2, 3)
]


def trips_url(month: date) -> str:
    """Where the TLC publishes a month's green taxi trips."""
    return f"{TLC}/trip-data/green_tripdata_{month:%Y-%m}.parquet"
```

The columns the team agreed on with the TLC. When the TLC added
`cbd_congestion_fee` in January 2025, the team agreed to it from February:

```python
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
CBD_FEE_AGREED_FROM = date(2025, 2, 1)


def agreed_columns(month: date) -> qa.Schema:
    """The columns agreed for a month's file."""
    if month < CBD_FEE_AGREED_FROM:
        return qa.Schema(COLUMNS)
    return qa.Schema([*COLUMNS, ("cbd_congestion_fee", pa.float64())])
```

The checks on the trips, the same for the file and the table. Most trips
have a passenger count, almost no fare is negative, almost no trip is
recorded twice, and almost every trip started in the month the delivery is
for. The checks tolerate a little, with `mostly=`, so they pass in an
ordinary month; a check that passes still records how many rows failed it.

```python
TRIP = [
    "VendorID",
    "lpep_pickup_datetime",
    "lpep_dropoff_datetime",
    "PULocationID",
    "DOLocationID",
]


def month_bounds(month: date) -> tuple[datetime, datetime]:
    """The first and the last moment of a month."""
    start = datetime(month.year, month.month, 1)
    next_month = (start + timedelta(days=32)).replace(day=1)
    return start, next_month - timedelta(microseconds=1)


def trip_checks(month: date) -> list[Rule]:
    """The checks every month's trips must pass."""
    first, last = month_bounds(month)
    return [
        qa.rules.NotNull("passenger_count", mostly=0.9),
        qa.rules.Between("fare_amount", 0, None, mostly=0.99),
        qa.rules.Unique(TRIP, name="one_record_per_trip", mostly=0.99),
        qa.rules.Between(
            "lpep_pickup_datetime", first, last, mostly=0.99, name="trips_in_the_month"
        ),
    ]
```

One suite for each asset, for one month. Each names its delivery by the
month:

```python
def tlc_file(month: date) -> qa.Suite:
    """The TLC's file for a month, checked as it arrives."""
    return qa.Suite(
        "tlc_green_trips",
        dataset=qa.sources.File(trips_url(month)),
        delivery=qa.Delivery(
            availability=qa.delivery.File(month=month),
            expected_schema=agreed_columns(month),
        ),
        checks=trip_checks(month),
    )


def team_table(table: Dataset, month: date) -> qa.Suite:
    """The month's rows in the team's table, checked where the table lives."""
    return qa.Suite(
        "green_trips_table",
        dataset=table,
        delivery=qa.Delivery(availability=qa.delivery.TablePartition(month=month)),
        checks=trip_checks(month),
    )


def zone_list(month: date) -> qa.Suite:
    """The TLC's list of taxi zones, checked each month."""
    return qa.Suite(
        "taxi_zones",
        dataset=qa.sources.File(f"{TLC}/misc/taxi_zone_lookup.csv"),
        delivery=qa.Delivery(availability=qa.delivery.File(month=month)),
        checks=[qa.rules.Unique("LocationID"), qa.rules.NotNull("Zone")],
    )
```

The team's table holds every month, each row with a `month` column. Here it
is in memory; how a team loads its tables is its own. The loader loads each
month it finds, without waiting for the file's checks:

```python
def load_team_table(months: list[date]) -> qa.sources.InMemory:
    """Every month's trips in one table, with the month each came in."""
    loaded = []
    for month in months:
        rows = pq.read_table(io.BytesIO(urlopen(trips_url(month)).read()))
        loaded.append(rows.append_column("month", pa.array([month] * rows.num_rows)))
    return qa.sources.InMemory(
        pa.concat_tables(loaded, promote_options="default"), name="green_trips"
    )
```

Each month, the three suites run, and each record is kept, as a pipeline
would keep it:

```python
def run_month(table: Dataset, month: date) -> list[dict]:
    """Runs the month's three suites and returns their records."""
    suites = (tlc_file(month), team_table(table, month), zone_list(month))
    return [qa.run(suite, runtime=PolarsRuntime()).to_dict() for suite in suites]


green_trips = load_team_table(MONTHS)
records = [record for month in MONTHS for record in run_month(green_trips, month)]
print(len(records), "records")
```

```text
45 records
```

## The records as tables

`qa.records.to_tables()` splits the records into tables. `runs` has one row
per run, with its suite, its `delivery_key` and what arrived; the others
have one row per thing a run saw or decided, each with its run's `suite` and
`delivery_key`. [Records as tables](records.md#records-as-tables) describes
every table. Polars SQL queries them, and prints each result whole:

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
    """Prints a query's result as a table."""
    print(sql.execute(text, eager=True))


query("SELECT suite, COUNT(*) AS runs FROM runs GROUP BY suite ORDER BY suite")
```

```text
| suite             | runs |
|-------------------|------|
| green_trips_table | 15   |
| taxi_zones        | 15   |
| tlc_green_trips   | 15   |
```

One table is the team's own: which deliveries it expects, and when each is
due. Quollara cannot know this, so the team writes it down, keyed the same
way. The TLC's trips are due eight weeks after the month ends:

```python
def due_date(month: date) -> date:
    """Eight weeks after the month ends."""
    next_month = (month + timedelta(days=32)).replace(day=1)
    return next_month + timedelta(weeks=8)


expected = pl.DataFrame(
    [
        {"suite": suite, "delivery_key": f"month={month}", "due": due_date(month)}
        for suite in ("tlc_green_trips", "green_trips_table", "taxi_zones")
        for month in MONTHS
    ]
)
sql.register("expected", expected)
query("SELECT * FROM expected WHERE suite = 'tlc_green_trips' LIMIT 3")
```

```text
| suite           | delivery_key     | due        |
|-----------------|------------------|------------|
| tlc_green_trips | month=2024-01-01 | 2024-03-28 |
| tlc_green_trips | month=2024-02-01 | 2024-04-26 |
| tlc_green_trips | month=2024-03-01 | 2024-05-27 |
```

## This month

### 1. What is the latest state of each asset?

The newest delivery of each asset, and how it went: the start of any
dashboard.

```python
query("""
SELECT suite, delivery_key, status, delivery_status
FROM (
    SELECT
        *,
        ROW_NUMBER() OVER (PARTITION BY suite ORDER BY delivery_key DESC) AS newest
    FROM runs
)
WHERE newest = 1
ORDER BY suite
""")
```

```text
| suite             | delivery_key     | status | delivery_status |
|-------------------|------------------|--------|-----------------|
| green_trips_table | month=2025-03-01 | passed | passed          |
| taxi_zones        | month=2025-03-01 | passed | passed          |
| tlc_green_trips   | month=2025-03-01 | passed | passed          |
```

All three were green for March 2025. A red one would say why in its
`delivery_status`, and question 4 would show the step and its reason.

### 2. Did every expected delivery arrive?

The expected deliveries, and how many were there when the run looked:

```python
query("""
SELECT
    e.suite,
    COUNT(*) AS expected,
    COUNT(s.run_id) AS arrived
FROM expected e
LEFT JOIN delivery_steps s
    ON s.suite = e.suite
    AND s.delivery_key = e.delivery_key
    AND s.step = 'availability'
    AND s.status = 'passed'
GROUP BY e.suite
ORDER BY e.suite
""")
```

```text
| suite             | expected | arrived |
|-------------------|----------|---------|
| green_trips_table | 15       | 15      |
| taxi_zones        | 15       | 15      |
| tlc_green_trips   | 15       | 15      |
```

Every expected delivery was there. A month the TLC had not published would be
expected but not arrived, and its run's availability step would say why;
[checking the delivery](delivery.md#a-month-that-has-not-arrived) shows one.

### 3. Was it on time?

When each of the TLC's files was last written, against when it was due:

```python
query("""
SELECT
    e.delivery_key,
    e.due,
    CAST(r.delivery_written_at AS DATE) AS written,
    CAST(r.delivery_written_at AS DATE) <= e.due AS on_time
FROM expected e
JOIN runs r
    ON r.suite = e.suite
    AND r.delivery_key = e.delivery_key
WHERE e.suite = 'tlc_green_trips'
ORDER BY e.delivery_key
""")
```

```text
| delivery_key     | due        | written    | on_time |
|------------------|------------|------------|---------|
| month=2024-01-01 | 2024-03-28 | 2024-03-21 | true    |
| month=2024-02-01 | 2024-04-26 | 2024-04-19 | true    |
| month=2024-03-01 | 2024-05-27 | 2024-05-22 | true    |
| month=2024-04-01 | 2024-06-26 | 2024-06-20 | true    |
| month=2024-05-01 | 2024-07-27 | 2024-07-18 | true    |
| month=2024-06-01 | 2024-08-26 | 2024-08-20 | true    |
| month=2024-07-01 | 2024-09-26 | 2024-09-18 | true    |
| month=2024-08-01 | 2024-10-27 | 2024-10-23 | true    |
| month=2024-09-01 | 2024-11-26 | 2024-11-20 | true    |
| month=2024-10-01 | 2024-12-27 | 2024-12-18 | true    |
| month=2024-11-01 | 2025-01-26 | 2025-01-17 | true    |
| month=2024-12-01 | 2025-02-26 | 2025-02-21 | true    |
| month=2025-01-01 | 2025-03-29 | 2025-04-23 | false   |
| month=2025-02-01 | 2025-04-26 | 2025-04-23 | true    |
| month=2025-03-01 | 2025-05-27 | 2025-05-21 | true    |
```

Every file but one was written before it was due: January 2025 was written
on 23 April, 25 days late. The zone list was written once, on 22 February
2024. The table's months have no write time of their own, because a
table's last change is the whole table's.

### 4. Could it be used, and was it as agreed?

Every step of a delivery that failed, with its reason:

```python
query("""
SELECT suite, delivery_key, step, reason, message
FROM delivery_steps
WHERE status = 'failed'
ORDER BY delivery_key, suite
""")
```

```text
| suite           | delivery_key     | step            | reason           | message                         |
|-----------------|------------------|-----------------|------------------|---------------------------------|
| tlc_green_trips | month=2025-01-01 | expected_schema | columns_mismatch | extra column cbd_congestion_fee |
```

And how the columns differed, one row for each difference:

```python
query("""
SELECT suite, delivery_key, kind, column_name, observed
FROM schema_mismatches
ORDER BY delivery_key
""")
```

```text
| suite           | delivery_key     | kind         | column_name        | observed |
|-----------------|------------------|--------------|--------------------|----------|
| tlc_green_trips | month=2025-01-01 | column_extra | cbd_congestion_fee | double   |
```

One delivery failed a step: the TLC's file for January 2025, whose columns
were not as agreed. From that month the TLC's files have a twenty-first
column, `cbd_congestion_fee`, for the congestion pricing that started in
Manhattan.

## Over time

### 5. How did a check do, month by month?

`check_results` keeps each check's counts in every run, whether it passed or
not. The negative fares, in the TLC's file and in the team's table:

```python
query("""
SELECT
    delivery_key,
    MAX(CASE WHEN suite = 'tlc_green_trips' THEN failing END) AS in_the_file,
    MAX(CASE WHEN suite = 'green_trips_table' THEN failing END) AS in_the_table
FROM check_results
WHERE check_id = 'between:fare_amount'
GROUP BY delivery_key
ORDER BY delivery_key
""")
```

```text
| delivery_key     | in_the_file | in_the_table |
|------------------|-------------|--------------|
| month=2024-01-01 | 182         | 182          |
| month=2024-02-01 | 172         | 172          |
| month=2024-03-01 | 196         | 196          |
| month=2024-04-01 | 213         | 213          |
| month=2024-05-01 | 222         | 222          |
| month=2024-06-01 | 184         | 184          |
| month=2024-07-01 | 177         | 177          |
| month=2024-08-01 | 185         | 185          |
| month=2024-09-01 | 157         | 157          |
| month=2024-10-01 | 147         | 147          |
| month=2024-11-01 | 144         | 144          |
| month=2024-12-01 | 165         | 165          |
| month=2025-01-01 | null        | 150          |
| month=2025-02-01 | 162         | 162          |
| month=2025-03-01 | 155         | 155          |
```

The check passed every month it ran, within its tolerance, yet between 144
and 222 fares a month were negative. A check that passes within its
tolerance still says how much it tolerated. In January 2025 the file's check
did not run, because the file was not as agreed; the table's did, and found
150.

### 6. Which asset failed most often?

```python
query("""
SELECT
    suite,
    COUNT(*) AS deliveries,
    SUM(CASE WHEN delivery_status = 'failed' THEN 1 ELSE 0 END) AS delivery_failed,
    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS run_failed
FROM runs
GROUP BY suite
ORDER BY run_failed DESC, suite
""")
```

```text
| suite             | deliveries | delivery_failed | run_failed |
|-------------------|------------|-----------------|------------|
| tlc_green_trips   | 15         | 1               | 1          |
| green_trips_table | 15         | 0               | 0          |
| taxi_zones        | 15         | 0               | 0          |
```

The TLC's file failed once, in January 2025; the team's table and the zone
list never did. `delivery_failed` counts the deliveries that could not be
used as agreed, and `run_failed` the runs that failed for any reason, a
check included.

### 7. When was it usable again?

Each delivery that changed state from the one before it, with the version of
what was agreed:

```python
query("""
SELECT suite, delivery_key, previous_status, status, agreement
FROM (
    SELECT
        suite,
        delivery_key,
        status,
        LAG(status) OVER (PARTITION BY suite ORDER BY delivery_key) AS previous_status,
        SUBSTR(delivery_version, 1, 12) AS agreement
    FROM runs
)
WHERE status <> previous_status
ORDER BY suite, delivery_key
""")
```

```text
| suite           | delivery_key     | previous_status | status | agreement    |
|-----------------|------------------|-----------------|--------|--------------|
| tlc_green_trips | month=2025-01-01 | passed          | failed | 1f4d48f6fe6f |
| tlc_green_trips | month=2025-02-01 | failed          | passed | 060015362013 |
```

The TLC's file went red in January 2025, and green again in February, when
the team agreed to the new column: the agreement's version changed with it.
The table and the zone list never changed state, so they are not listed.

### 8. What changed since the previous delivery?

Each delivery's data version against the one before it. The same version
means the same data:

```python
query("""
SELECT
    suite,
    COUNT(*) AS deliveries,
    COUNT(delivery_data_version) AS with_a_version,
    SUM(CASE WHEN delivery_data_version = previous THEN 1 ELSE 0 END)
        AS same_as_previous
FROM (
    SELECT
        suite,
        delivery_data_version,
        LAG(delivery_data_version)
            OVER (PARTITION BY suite ORDER BY delivery_key) AS previous
    FROM runs
)
GROUP BY suite
ORDER BY suite
""")
```

```text
| suite             | deliveries | with_a_version | same_as_previous |
|-------------------|------------|----------------|------------------|
| green_trips_table | 15         | 0              | 0                |
| taxi_zones        | 15         | 15             | 14               |
| tlc_green_trips   | 15         | 15             | 0                |
```

A month of a table has no version of its own, but its rows say how much
arrived. The team's table, month by month:

```python
query("""
SELECT
    delivery_key,
    delivery_rows,
    delivery_rows - LAG(delivery_rows)
        OVER (PARTITION BY suite ORDER BY delivery_key) AS change
FROM runs
WHERE suite = 'green_trips_table'
ORDER BY delivery_key
""")
```

```text
| delivery_key     | delivery_rows | change |
|------------------|---------------|--------|
| month=2024-01-01 | 56551         | null   |
| month=2024-02-01 | 53577         | -2974  |
| month=2024-03-01 | 57457         | 3880   |
| month=2024-04-01 | 56471         | -986   |
| month=2024-05-01 | 61003         | 4532   |
| month=2024-06-01 | 54748         | -6255  |
| month=2024-07-01 | 51837         | -2911  |
| month=2024-08-01 | 51771         | -66    |
| month=2024-09-01 | 54440         | 2669   |
| month=2024-10-01 | 56147         | 1707   |
| month=2024-11-01 | 52222         | -3925  |
| month=2024-12-01 | 53994         | 1772   |
| month=2025-01-01 | 48326         | -5668  |
| month=2025-02-01 | 46621         | -1705  |
| month=2025-03-01 | 51539         | 4918   |
```

The zone list had the same version in fourteen deliveries after its first:
the same file every month, as a list that rarely changes should be. Every
month's trip file was new. The table's months have no version, because a
month is only part of the table; their rows say how much arrived instead,
between 46,621 and 61,003 trips. Whether the same data again is right is the
team's call: for the zone list, expected; for a month's trips, the wrong
file.

### 9. Is each delivery the month it claims to be?

`trips_in_the_month` asks the data itself: how many trips did not start in
the delivery's month?

```python
query("""
SELECT
    delivery_key,
    MAX(CASE WHEN suite = 'tlc_green_trips' THEN failing END) AS in_the_file,
    MAX(CASE WHEN suite = 'green_trips_table' THEN failing END) AS in_the_table
FROM check_results
WHERE check_id = 'trips_in_the_month'
GROUP BY delivery_key
ORDER BY delivery_key
""")
```

```text
| delivery_key     | in_the_file | in_the_table |
|------------------|-------------|--------------|
| month=2024-01-01 | 2           | 2            |
| month=2024-02-01 | 6           | 6            |
| month=2024-03-01 | 10          | 10           |
| month=2024-04-01 | 4           | 4            |
| month=2024-05-01 | 9           | 9            |
| month=2024-06-01 | 13          | 13           |
| month=2024-07-01 | 26          | 26           |
| month=2024-08-01 | 20          | 20           |
| month=2024-09-01 | 34          | 34           |
| month=2024-10-01 | 7           | 7            |
| month=2024-11-01 | 15          | 15           |
| month=2024-12-01 | 18          | 18           |
| month=2025-01-01 | null        | 43           |
| month=2025-02-01 | 19          | 19           |
| month=2025-03-01 | 11          | 11           |
```

A few trips each month started outside it, at most 43, such as trips that
began just before midnight on the last day of the month before: well within
the check's 1%.

Had the TLC published January's file again under February's name, nothing
about the delivery would look wrong: the file would be there, readable, with
the columns agreed for February. The data says otherwise:

```python
resent = qa.Suite(
    "tlc_green_trips",
    dataset=qa.sources.File(trips_url(date(2025, 1, 1))),
    delivery=qa.Delivery(availability=qa.delivery.File(month=date(2025, 2, 1))),
    checks=trip_checks(date(2025, 2, 1)),
)
outcome = qa.run(resent, runtime=PolarsRuntime()).check("trips_in_the_month")
print(outcome.status, outcome.message)
```

```text
failed 48289 of 48326 values are outside [2025-02-01 00:00:00, 2025-02-28 23:59:59.999999]; values range from 2024-12-25 23:13:15 to 2025-02-05 18:46:24
```

48,289 of the 48,326 trips did not start in February.

## Across assets and definitions

### 10. How does one month look across assets?

The same key joins the TLC's file to the team's table, month by month. The
months where either was not green:

```python
query("""
SELECT
    f.delivery_key,
    f.delivery_status AS tlc_file,
    t.delivery_status AS team_table,
    t.status AS team_table_checks
FROM runs f
JOIN runs t ON t.delivery_key = f.delivery_key
WHERE f.suite = 'tlc_green_trips'
    AND t.suite = 'green_trips_table'
    AND (f.status <> 'passed' OR t.status <> 'passed')
""")
```

```text
| delivery_key     | tlc_file | team_table | team_table_checks |
|------------------|----------|------------|-------------------|
| month=2025-01-01 | failed   | passed     | passed            |
```

In January 2025 the TLC's file was not as agreed, but the team's table
loaded it anyway, and its checks passed. The loader did not wait for the
file's checks; whether it should is the team's decision.

### 11. What did nobody check?

Two kinds of blind spot. First, checks that did not decide, and what stopped
them:

```python
query("""
SELECT suite, delivery_key, check_id, status, stopped_by
FROM check_results
WHERE status IN ('not_run', 'error')
ORDER BY suite, delivery_key, position
""")
```

```text
| suite           | delivery_key     | check_id                 | status  | stopped_by      |
|-----------------|------------------|--------------------------|---------|-----------------|
| tlc_green_trips | month=2025-01-01 | not_null:passenger_count | not_run | expected_schema |
| tlc_green_trips | month=2025-01-01 | between:fare_amount      | not_run | expected_schema |
| tlc_green_trips | month=2025-01-01 | one_record_per_trip      | not_run | expected_schema |
| tlc_green_trips | month=2025-01-01 | trips_in_the_month       | not_run | expected_schema |
```

Second, agreed columns that no check reads, in the latest agreement:

```python
query("""
SELECT e.column_name
FROM expected_columns e
WHERE e.delivery_version IN (
        SELECT delivery_version FROM runs
        WHERE suite = 'tlc_green_trips' AND delivery_key = 'month=2025-03-01')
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

The TLC's file for January 2025 was not as agreed, so none of its four
checks ran on it; the table's did. And fourteen of the twenty-one agreed
columns are read by no check, among them every amount but the fare.

### 12. Did a check's definition change?

Each check's definition has a version. A check whose version changes meant
something else from then on, such as a tolerance relaxed from 99% to 90%:

```python
query("""
SELECT suite, check_id, COUNT(DISTINCT check_version) AS versions
FROM check_results
GROUP BY suite, check_id
ORDER BY suite, check_id
""")
```

```text
| suite             | check_id                 | versions |
|-------------------|--------------------------|----------|
| green_trips_table | between:fare_amount      | 1        |
| green_trips_table | not_null:passenger_count | 1        |
| green_trips_table | one_record_per_trip      | 1        |
| green_trips_table | trips_in_the_month       | 15       |
| taxi_zones        | not_null:Zone            | 1        |
| taxi_zones        | unique:LocationID        | 1        |
| tlc_green_trips   | between:fare_amount      | 1        |
| tlc_green_trips   | not_null:passenger_count | 1        |
| tlc_green_trips   | one_record_per_trip      | 1        |
| tlc_green_trips   | trips_in_the_month       | 15       |
```

Every check kept one version for the fifteen months but
`trips_in_the_month`, whose bounds are the month's, so each month has its
own, as written. A check that means the same every month and still shows a
second version was changed: [analysing records](analysis.md#did-a-check-get-worse-over-time)
shows a rule relaxed mid-way, and what it hid.

## What the records decide, and what the team decides

The records keep what each run saw and decided: which delivery, what
arrived, whether it was usable and why not, and every check's counts. When a
month is due, whether a loader should wait for a check, which tolerance is
right and which column deserves a check are the team's to decide, from
those facts.
