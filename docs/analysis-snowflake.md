# Analysing records in Snowflake

[A year of records](analysis-taxi.md) answers twelve questions about a real
feed from Quollara's records, with Polars SQL. This page does the same in
Snowflake: the team's table is checked inside Snowflake, the records' tables
are kept there, and the questions are answered with Snowflake SQL. What each
answer means is explained on that page; this one shows the same steps in
Snowflake, and says where its SQL differs.

The code needs a Snowflake account, `pip install "quollara[snowflake]"`, and
a connection named `quollara` in `~/.snowflake/connections.toml`, as
[Snowflake tables](sources/snowflake.md) explains, so the docs tests do not
run it. Its results were captured from one run on 24 November 2026; the data
does not change, so another run finds the same.

## Where each check runs

| Asset | Lives in | Checked | Tells the team |
| --- | --- | --- | --- |
| `tlc_green_trips`, the TLC's file | the TLC's server | as it arrives, in Polars, `File(month=...)` | whether the TLC delivered on time and as agreed |
| `green_trips_table`, the team's table | **Snowflake, `GREEN_TRIPS_MONTHLY`** | **inside Snowflake**, `TablePartition(month=...)` | whether the team loaded the month well |
| `taxi_zones`, the TLC's zone list | the TLC's server | as it arrives, in Polars, `File(month=...)` | whether the reference list is still there and sound |

A delivery is checked where it arrives, so only the team's table moves to
Snowflake. The team loads every month of the TLC's trips into
`GREEN_TRIPS_MONTHLY`, with the file's columns under their own names and a
`month` column: 806,704 trips from January 2024 to March 2025. How a team
loads its tables is its own; Quollara checks them where they are.

## The setup

The months, the agreed columns, the checks and the three suites are those of
[a year of records](analysis-taxi.md#the-setup), unchanged; run its setup
blocks up to `run_month` first. One step differs: the team's table is in
Snowflake, and `SnowflakeRuntime()` checks it there. Each month's run reads
only that month's rows, and only the counts leave Snowflake.

<!-- skip: needs a Snowflake account -->
```python
from quollara.runtimes.snowflake import SnowflakeRuntime

green_trips = qa.sources.Snowflake("quollara").table("GREEN_TRIPS_MONTHLY")


def run_month(table: Dataset, month: date) -> list[dict]:
    """Runs the month's suites: the table in Snowflake, the files in Polars."""
    runs = (
        (tlc_file(month), PolarsRuntime()),
        (team_table(table, month), SnowflakeRuntime()),
        (zone_list(month), PolarsRuntime()),
    )
    return [qa.run(suite, runtime=runtime).to_dict() for suite, runtime in runs]


records = [record for month in MONTHS for record in run_month(green_trips, month)]
print(len(records), "records")
```

```text
45 records
```

## The records in Snowflake

`qa.records.to_tables(records)` gives the records' tables, which the team
keeps in Snowflake beside its other data, appending each run's rows once.
Here they are in the same schema as the trips, as `RUNS`, `DELIVERY_STEPS`,
`CHECK_RESULTS` and the others, with the same columns.
[Loading the tables into a warehouse](records.md#loading-the-tables-into-a-warehouse)
says how to key and partition them.

The queries run through the Snowflake connector, and Polars prints each
result whole, with the column names in lower case. Snowflake keeps names
written without quotes in capitals, so a query may write `runs` for `RUNS`:

<!-- skip: needs a Snowflake account -->
```python
import snowflake.connector

connection = snowflake.connector.connect(connection_name="quollara")
cursor = connection.cursor()
pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
    tbl_rows=-1,
    tbl_width_chars=120,
    fmt_str_lengths=80,
)


def execute(text: str) -> None:
    """Runs a statement that returns no rows, such as CREATE."""
    cursor.execute(text)


def query(text: str) -> None:
    """Prints a query's result as a table."""
    cursor.execute(text)
    result = cursor.fetch_arrow_all(force_return_table=True)
    print(pl.from_arrow(result).rename(str.lower))


query("SELECT suite, COUNT(*) AS runs FROM runs GROUP BY suite ORDER BY suite")
```

```text
| suite             | runs |
|-------------------|------|
| green_trips_table | 15   |
| taxi_zones        | 15   |
| tlc_green_trips   | 15   |
```

The team's own table of expected deliveries, with when each is due, is
written in Snowflake SQL: fifteen months from `GENERATOR`, for each of the
three assets, keyed the same way as the records:

<!-- skip: needs a Snowflake account -->
```python
execute("""
CREATE OR REPLACE TEMPORARY TABLE expected AS
SELECT
    s.suite,
    'month=' || TO_CHAR(m.month, 'YYYY-MM-DD') AS delivery_key,
    DATEADD(week, 8, DATEADD(month, 1, m.month)) AS due
FROM (
    SELECT DATEADD(month, ROW_NUMBER() OVER (ORDER BY SEQ4()) - 1, '2024-01-01'::DATE)
        AS month
    FROM TABLE(GENERATOR(ROWCOUNT => 15))
) m
CROSS JOIN (
    SELECT column1 AS suite
    FROM VALUES ('tlc_green_trips'), ('green_trips_table'), ('taxi_zones')
) s
""")
query("""
SELECT *
FROM expected
WHERE suite = 'tlc_green_trips'
ORDER BY delivery_key
LIMIT 3
""")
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

Snowflake's `QUALIFY` keeps the newest row of each asset without a subquery:

<!-- skip: needs a Snowflake account -->
```python
query("""
SELECT suite, delivery_key, status, delivery_status
FROM runs
QUALIFY ROW_NUMBER() OVER (PARTITION BY suite ORDER BY delivery_key DESC) = 1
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

### 2. Did every expected delivery arrive?

<!-- skip: needs a Snowflake account -->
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

### 3. Was it on time?

<!-- skip: needs a Snowflake account -->
```python
query("""
SELECT
    e.delivery_key,
    e.due,
    r.delivery_written_at::DATE AS written,
    r.delivery_written_at::DATE <= e.due AS on_time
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

### 4. Could it be used, and was it as agreed?

<!-- skip: needs a Snowflake account -->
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

And how the columns differed:

<!-- skip: needs a Snowflake account -->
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

## Over time

### 5. How did a check do, month by month?

<!-- skip: needs a Snowflake account -->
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

In January 2025 the table's check ran in Snowflake while the file's did not:
the same 150 negative fares as on
[a year of records](analysis-taxi.md#5-how-did-a-check-do-month-by-month).

### 6. Which asset failed most often?

<!-- skip: needs a Snowflake account -->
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

### 7. When was it usable again?

`QUALIFY` filters on the window, here the status of the delivery before:

<!-- skip: needs a Snowflake account -->
```python
query("""
SELECT
    suite,
    delivery_key,
    LAG(status) OVER (PARTITION BY suite ORDER BY delivery_key) AS previous_status,
    status,
    SUBSTR(delivery_version, 1, 12) AS agreement
FROM runs
QUALIFY status <> previous_status
ORDER BY suite, delivery_key
""")
```

```text
| suite           | delivery_key     | previous_status | status | agreement    |
|-----------------|------------------|-----------------|--------|--------------|
| tlc_green_trips | month=2025-01-01 | passed          | failed | 1f4d48f6fe6f |
| tlc_green_trips | month=2025-02-01 | failed          | passed | 060015362013 |
```

### 8. What changed since the previous delivery?

Snowflake counts the deliveries whose version is the one before with
`COUNT_IF`:

<!-- skip: needs a Snowflake account -->
```python
query("""
SELECT
    suite,
    COUNT(*) AS deliveries,
    COUNT(delivery_data_version) AS with_a_version,
    COUNT_IF(delivery_data_version = previous) AS same_as_previous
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

The table's months, by their rows:

<!-- skip: needs a Snowflake account -->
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

A month of the table has no version of its own in Snowflake either:
Snowflake keeps when a table last changed, but that is the whole table's.

### 9. Is each delivery the month it claims to be?

<!-- skip: needs a Snowflake account -->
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

## Across assets and definitions

### 10. How does one month look across assets?

<!-- skip: needs a Snowflake account -->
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

### 11. What did nobody check?

<!-- skip: needs a Snowflake account -->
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

And the agreed columns that no check reads:

<!-- skip: needs a Snowflake account -->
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

### 12. Did a check's definition change?

<!-- skip: needs a Snowflake account -->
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

## What it costs

The team's table is checked with a handful of queries a month inside
Snowflake, and the twelve questions are small queries on tables of a few
hundred rows. Snowflake bills the warehouse by the second while it runs, for
at least a minute each time it starts, so an extra-small warehouse is enough
for all of it. Every query a run sent is in its record's `engine_jobs`, by
Snowflake's query ID, so `QUERY_HISTORY` shows what each run did.
