# Report in Snowflake

<!-- live -->
<!-- service: snowflake -->

The records of a team's runs grow with every run, and the questions about
them come from people who work in the team's warehouse. This page loads the
quarter of [The data incident loop](README.md) into Snowflake, adds the
team's own data, and answers the data owner's questions of the
[Report](report.md) in Snowflake SQL. The answers are the same as on the
Report page.

Install the Snowflake connector with its pandas extra, and add a named
connection, as in [Snowflake](../sources/snowflake.md#use-a-named-connection).
The connection's role needs to create tables and views in the connection's
schema.

## Load the records

Run the quarter, and turn its records into tables:

```python
import polars as pl
import pyarrow as pa
import snowflake.connector
from snowflake.connector.pandas_tools import write_pandas

import quollara as qa

import green_trips
import quarter

quarter.replay_quarter()
tables = qa.records.to_tables(green_trips.saved_records())
```

Load each table into the connection's schema. The record tables keep their
times in UTC, so the session uses UTC too:

```python
connection = snowflake.connector.connect(connection_name="analytics")
cursor = connection.cursor()
cursor.execute("ALTER SESSION SET TIMEZONE = 'UTC'")


def load(name: str, table: pa.Table) -> None:
    """Loads an Arrow table into the schema, in place of what it held.

    Its columns are in upper case, as Snowflake keeps names written
    without quotes, so a query can name them in any case.
    """
    rows = table.to_pandas()
    rows.columns = [column.upper() for column in rows.columns]
    write_pandas(
        connection,
        rows,
        name.upper(),
        auto_create_table=True,
        overwrite=True,
        use_logical_type=True,
    )


for name in ("runs", "delivery_steps", "check_results", "source_files"):
    load(name, tables[name])
    rows = cursor.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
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

The function `query` prints the answer of a query:

```python
pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
    tbl_rows=-1,
    tbl_width_chars=120,
    fmt_str_lengths=60,
)


def query(text: str) -> None:
    """Prints the answer of a query, with lowercase column names."""
    answer = pl.from_arrow(cursor.execute(text).fetch_arrow_all())
    print(answer.rename(str.lower))
```

The calendar of the deliveries that the team expects is a table of the
warehouse, made from the dates of the quarter:

```python
cursor.execute("""
CREATE OR REPLACE TABLE calendar AS
WITH days AS (
    SELECT DATEADD(day, ROW_NUMBER() OVER (ORDER BY SEQ4()) - 1, '2024-12-01'::DATE) AS day
    FROM TABLE(GENERATOR(ROWCOUNT => 90))
)
SELECT 'file_date=' || TO_CHAR(day, 'YYYY-MM-DD') AS delivery_key,
       day AS file_date,
       TO_CHAR(day, 'YYYY-MM') AS month,
       DATEADD(hour, 30, day::TIMESTAMP_TZ) AS file_due_at,
       DATEADD(hour, 31, day::TIMESTAMP_TZ) AS usable_due_at
FROM days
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
       COUNT_IF(w.written_at <= c.file_due_at) AS on_time,
       COUNT_IF(w.written_at > c.file_due_at) AS late,
       COUNT_IF(b.step = 'readable') AS unreadable,
       COUNT_IF(b.step = 'expected_schema') AS columns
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

The view `usable` holds the time when each delivery's lake check first passed:

```python
cursor.execute("""
CREATE OR REPLACE VIEW usable AS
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
       COUNT_IF(usable_at <= usable_due_at) AS on_time,
       ROUND(100 * COUNT_IF(usable_at <= usable_due_at) / COUNT(*), 1) AS on_time_pct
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

The labels of a run are JSON text, which `PARSE_JSON` reads:

```python
query("""
WITH failures AS (
    SELECT r.delivery_key, r.started_at,
           PARSE_JSON(r.labels):task_id::STRING AS task_id,
           COALESCE(s.step || ': ' || s.reason, c.check_id) AS broken
    FROM runs r
    LEFT JOIN delivery_steps s ON s.run_id = r.run_id AND s.status = 'failed'
    LEFT JOIN check_results c ON c.run_id = r.run_id AND c.status = 'failed'
    WHERE r.status = 'failed'
)
SELECT u.file_date,
       TIMESTAMPDIFF(minute, u.usable_due_at, u.usable_at) AS minutes_late,
       COALESCE(f.task_id, 'none') AS failed_task,
       COALESCE(f.broken, 'no check ran by 07:00') AS broken
FROM usable u
LEFT JOIN failures f ON f.delivery_key = u.delivery_key
WHERE u.usable_at > u.usable_due_at
QUALIFY ROW_NUMBER() OVER (PARTITION BY u.delivery_key ORDER BY f.started_at) = 1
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

## Clean up

Drop the tables and the view when you no longer need them:

```python
cursor.execute("DROP VIEW usable")
for name in (
    "runs",
    "delivery_steps",
    "check_results",
    "source_files",
    "calendar",
):
    cursor.execute(f"DROP TABLE {name}")
connection.close()
```
