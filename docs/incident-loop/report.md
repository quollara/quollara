# Report

<!-- live -->

At the end of the quarter, questions come from every side. Operations asks
whether this morning's data is usable. The data owner asks whether the
producer kept its contract, and whether the team kept its service level.
Engineers ask what keeps failing and what no check covers. Management asks how
healthy the data was, and where to invest. An auditor asks what exactly ran on
one day.

Each question needs facts about every run, in one place and with one meaning.
Quollara records those facts. It does not decide what counts as late, as
healthy or as an incident, because each team decides that from its own
agreements. The team keeps those decisions in its own tables, such as the
times when it expects each delivery and the incidents it opened. Each answer
joins the two.

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../assets/diagrams/answers-dark.svg">
<img src="../assets/diagrams/answers-light.svg" alt="The record tables and the team's own tables, joined to answer each question">
</picture>

This page runs the quarter of [The data incident loop](README.md), with the
seven incidents of [Work an incident](incident.md), and answers the questions
of each role with SQL on the records. Each question says why it matters,
shows the query and its answer, and says how to read the answer.

## Load the records

Run the DAG for every day of the quarter. Each check saves a record, as in
production:

```python
import io
from datetime import UTC, date, datetime, time, timedelta

import altair as alt
import polars as pl

import quollara as qa

import charts
import green_trips
import quarter

quarter.replay_quarter()
records = green_trips.saved_records()
print(f"Records:  {len(records)}")
```

```text
Records:  191
```

There are 191 records for 90 deliveries: the DAG checks each delivery twice,
and the incidents add retries and reruns. `qa.records.to_tables` turns the
records into tables. The labels of each run are JSON text, so the team adds
the Airflow task and try as columns of their own:

```python
tables = qa.records.to_tables(records)
frames = {name: pl.from_arrow(table) for name, table in tables.items()}
label = pl.col("labels").str.json_path_match
frames["runs"] = frames["runs"].with_columns(
    label("$.task_id").alias("task_id"),
    label("$.try_number").cast(pl.Int64).alias("try_number"),
)
sql = pl.SQLContext(frames)
pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
    tbl_rows=-1,
    tbl_width_chars=120,
    fmt_str_lengths=60,
    float_precision=1,
)


def query(text: str) -> None:
    """Prints the answer of a query on the tables."""
    print(sql.execute(text, eager=True))


for name in ("runs", "delivery_steps", "check_results", "source_files"):
    print(f"{name + ':':<16}{tables[name].num_rows} rows")
```

```text
runs:           191 rows
delivery_steps: 671 rows
check_results:  887 rows
source_files:   188 rows
```

These four tables hold most answers:

| Table | One row for each | Holds |
| --- | --- | --- |
| `runs` | Run | The suite, the delivery key, the times, the status, the delivery's status and data version, and the labels |
| `delivery_steps` | Step of a run's delivery | The status of availability, readable, expected schema and rows, with the reason when a step failed |
| `check_results` | Check of a run | The check, its version, its status, what it measured and what it required |
| `source_files` | File that a run read | The file, its size, when it was written, and its SHA-256 |

[Record tables](../record-tables.md) describes every table and its keys.

## Add the team's own data

The records say what happened. What the team expected, and what it calls an
incident, are the team's own data. The calendar lists each expected delivery
of the quarter, with its two due times: the file by 06:00, and the usable
trips by 07:00:

```python
def morning(day: date, hour: int) -> datetime:
    """Returns a time on the morning after a day, in UTC."""
    return datetime.combine(day + timedelta(days=1), time(hour), tzinfo=UTC)


days = quarter.days()
calendar = pl.DataFrame({
    "delivery_key": [f"file_date={day}" for day in days],
    "file_date": days,
    "month": [f"{day:%Y-%m}" for day in days],
    "week": [day - timedelta(days=day.weekday()) for day in days],
    "file_due_at": [morning(day, 6) for day in days],
    "usable_due_at": [morning(day, 7) for day in days],
}).with_columns(pl.col("file_due_at", "usable_due_at").dt.cast_time_unit("us"))
sql.register("calendar", calendar)
query("SELECT * FROM calendar WHERE file_date = '2025-01-01'")
```

```text
| delivery_key         | file_date  | month   | week       | file_due_at             | usable_due_at           |
|----------------------|------------|---------|------------|-------------------------|-------------------------|
| file_date=2025-01-01 | 2025-01-01 | 2025-01 | 2024-12-30 | 2025-01-02 06:00:00 UTC | 2025-01-02 07:00:00 UTC |
```

The incident table is an export of the team's incident tracker, as CSV.
Each incident names the days of trips that it affected, its severity, and
when the team opened and resolved it:

```python
tracker_export = """\
incident,severity,first_day,last_day,opened_at,resolved_at
INC-101,L2,2024-12-11,2024-12-11,2024-12-12T06:05:00Z,2024-12-12T09:15:00Z
INC-102,L2,2024-12-18,2024-12-18,2024-12-19T06:05:00Z,2024-12-19T11:15:00Z
INC-103,L2,2025-01-01,2025-01-02,2025-01-02T06:05:00Z,2025-01-03T14:45:00Z
INC-104,L1,2025-01-20,2025-01-20,2025-01-21T09:40:00Z,2025-01-21T11:15:00Z
INC-105,L3,2025-02-05,2025-02-05,2025-02-06T06:05:00Z,2025-02-06T14:45:00Z
INC-106,L1,2025-02-10,2025-02-12,2025-02-11T06:15:00Z,2025-02-13T10:15:00Z
INC-107,L2,2025-02-20,2025-02-20,2025-02-21T06:05:00Z,2025-02-21T12:45:00Z
"""
incidents = pl.read_csv(io.StringIO(tracker_export), try_parse_dates=True)
sql.register("incidents", incidents)
```

## Operations

### Is this morning's data usable?

**Why it matters.** At 08:00 on 21 February, the dashboard should show the
trips of 20 February. Before anyone asks, operations needs to know whether the
trips are usable and, if not, why. The answer decides whether to warn the
consumers.

The view `failures` names what broke an agreement in each failed run: a
delivery step with its reason, or a check. The later answers use it too.

```python
sql.register(
    "failures",
    sql.execute("""
SELECT r.run_id, r.suite, r.task_id, r.delivery_key, r.started_at,
       COALESCE(s.step || ': ' || s.reason, c.check_id) AS broken
FROM runs r
LEFT JOIN delivery_steps s ON s.run_id = r.run_id AND s.status = 'failed'
LEFT JOIN check_results c ON c.run_id = r.run_id AND c.status = 'failed'
WHERE r.status = 'failed'
"""),
)
query("""
SELECT r.task_id, r.started_at, r.status, f.broken
FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY suite ORDER BY started_at DESC) AS n
    FROM runs
    WHERE delivery_key = 'file_date=2025-02-20' AND started_at <= '2025-02-21 08:00'
) r
LEFT JOIN failures f USING (run_id)
WHERE r.n = 1
""")
```

```text
| task_id       | started_at              | status | broken           |
|---------------|-------------------------|--------|------------------|
| check_landing | 2025-02-21 06:00:00 UTC | failed | trips_of_the_day |
```

**How to read it.** The latest check of the delivery failed on
`trips_of_the_day`, and no check of the lake ran, so the dashboard has no trips
of 20 February. The file is there and as agreed, but its trips are of another
day. Operations warns the consumers, and the team asks the producer for the
right file.

## Data owners

### Did the producer keep the data contract?

**Why it matters.** The data contract is the producer's promise. When the
producer breaks it, the team loses time and the consumers wait. To hold the
producer to its contract, the data owner needs to know how often, and how,
the producer broke it: a file written late, a file that cannot be read, or
columns that changed.

```python
query("""
SELECT c.month, COUNT(*) AS due,
       SUM(CASE WHEN w.written_at <= c.file_due_at THEN 1 ELSE 0 END) AS on_time,
       SUM(CASE WHEN w.written_at > c.file_due_at THEN 1 ELSE 0 END) AS late,
       SUM(CASE WHEN b.step = 'readable' THEN 1 ELSE 0 END) AS unreadable,
       SUM(CASE WHEN b.step = 'expected_schema' THEN 1 ELSE 0 END) AS columns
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

**How to read it.** Each row counts the deliveries of a month. A file is on
time when the producer wrote it by 06:00: `modified_at` is when the file says
it was written. In three months, the producer wrote one file late, sent one
file that could not be read, and changed the columns of two files. The
contract held on 86 of 90 deliveries. The data owner can raise each breach
with the producer with its date and reason.

### Were the trips usable when the consumers needed them?

**Why it matters.** The service level is the team's promise to its
consumers: the trips of each day are usable in the lake by 07:00. Trips are
usable when the lake check of their delivery passed. A missed morning means a
dashboard without data. The data owner reports this number to the consumers
each month.

```python
sql.register(
    "usable",
    sql.execute("""
SELECT c.*, MIN(r.finished_at) AS usable_at
FROM calendar c
LEFT JOIN runs r
    ON r.delivery_key = c.delivery_key
    AND r.suite = 'green_trips_lake'
    AND r.status = 'passed'
GROUP BY ALL
"""),
)
query("""
SELECT month, COUNT(*) AS due,
       SUM(CASE WHEN usable_at <= usable_due_at THEN 1 ELSE 0 END) AS on_time,
       100 * CAST(SUM(CASE WHEN usable_at <= usable_due_at THEN 1 ELSE 0 END) AS DOUBLE)
           / COUNT(*) AS on_time_pct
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

**How to read it.** The calendar is the denominator, so a delivery that no
check looked at still counts as due, and as missed. The share of mornings with
usable trips fell each month. The producer kept its contract on most of those
deliveries, so the next question is why.

### Why was a delivery late, and on whose side?

**Why it matters.** Every late delivery looks the same to a consumer: no data
on the dashboard. A strategy to prevent it needs the causes told apart,
because each cause has a different owner. A late file is the producer's, a
broken load is the team's, and a requirement that fails is a question for the
data owner.

For each late delivery, the first failure says where the delivery stopped:

```python
query("""
SELECT u.file_date, u.usable_at - u.usable_due_at AS late_by,
       COALESCE(f.task_id, 'none') AS failed_task,
       COALESCE(f.broken, 'no check ran by 07:00') AS broken
FROM usable u
LEFT JOIN (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY delivery_key ORDER BY started_at) AS n
    FROM failures
) f ON f.delivery_key = u.delivery_key AND f.n = 1
WHERE u.usable_at > u.usable_due_at
ORDER BY u.file_date
""")
```

```text
| file_date  | late_by   | failed_task   | broken                            |
|------------|-----------|---------------|-----------------------------------|
| 2024-12-11 | 2h 10m    | check_landing | availability: file_missing        |
| 2024-12-18 | 4h 10m    | check_landing | readable: data_invalid            |
| 2025-01-01 | 1d 7h 40m | check_landing | expected_schema: columns_mismatch |
| 2025-01-02 | 7h 40m    | check_landing | expected_schema: columns_mismatch |
| 2025-01-20 | 4h 10m    | none          | no check ran by 07:00             |
| 2025-02-05 | 7h 40m    | check_landing | not_null:passenger_count          |
| 2025-02-10 | 2d 3h 5m  | check_lake    | one_record_per_trip               |
| 2025-02-11 | 1d 3h 5m  | check_lake    | one_record_per_trip               |
| 2025-02-12 | 3h 5m     | check_lake    | one_record_per_trip               |
| 2025-02-20 | 5h 40m    | check_landing | trips_of_the_day                  |
```

**How to read it.** Ten deliveries missed the service level, for seven
different causes. Four are breaches of the data contract by the producer: a
late file, a file that cannot be read, and changed columns twice. Two are
business requirements that the producer's data broke. Three are the team's
own load, found by the lake check while the landing check had passed. On 20
January no check ran at all, so the cause is the team's scheduler, which only
the calendar shows.

The same symptom has different causes, and only one of the ten was a file that
arrived late. The data owner can now say "the producer broke its contract four
times this quarter, its data broke a requirement twice, and our own pipeline
and scheduler caused four of the late mornings", and plan with the producer
and with the team.

### How long did each incident take, and do the records confirm the fix?

**Why it matters.** Management asks how long the team takes to resolve an
incident. The incident tracker says when the team closed each incident. The
records say when the trips were usable again. An incident closed before its
data was usable again was not resolved.

```python
query("""
SELECT i.incident, i.severity, i.resolved_at - i.opened_at AS took,
       MAX(u.usable_at) AS usable_again,
       MAX(u.usable_at) <= i.resolved_at AS confirmed
FROM incidents i
JOIN usable u ON u.file_date BETWEEN i.first_day AND i.last_day
GROUP BY i.incident, i.severity, i.opened_at, i.resolved_at
ORDER BY i.incident
""")
```

```text
| incident | severity | took      | usable_again            | confirmed |
|----------|----------|-----------|-------------------------|-----------|
| INC-101  | L2       | 3h 10m    | 2024-12-12 09:10:00 UTC | true      |
| INC-102  | L2       | 5h 10m    | 2024-12-19 11:10:00 UTC | true      |
| INC-103  | L2       | 1d 8h 40m | 2025-01-03 14:40:00 UTC | true      |
| INC-104  | L1       | 1h 35m    | 2025-01-21 11:10:00 UTC | true      |
| INC-105  | L3       | 8h 40m    | 2025-02-06 14:40:00 UTC | true      |
| INC-106  | L1       | 2d 4h     | 2025-02-13 10:05:00 UTC | true      |
| INC-107  | L2       | 6h 40m    | 2025-02-21 12:40:00 UTC | true      |
```

**How to read it.** `took` is the time from opening to closing, from the
tracker. `usable_again` is when the lake check passed for the last affected
day, from the records. Each incident was closed after its data was usable
again, so the records confirm every resolution. The two L1 incidents differ
widely: the missed scheduler run took under two hours, and the team's own
duplicate load took more than two days.

## Engineers and analysts

### Is the data getting worse?

**Why it matters.** On 6 February the data owner relaxed the requirement on
passenger counts, from 94% of trips to 90%. A relaxed requirement lets the
data through, and it can hide a problem that keeps growing. The check still
measures the share, so the team can see the trend under the requirement.

The latest attempt of each delivery holds what it measured:

```python
sql.register(
    "latest",
    sql.execute("""
SELECT * FROM (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY suite, delivery_key ORDER BY started_at DESC
    ) AS n
    FROM runs
) WHERE n = 1
"""),
)
query("""
SELECT c.week,
       AVG(100 * CAST(k.failing AS DOUBLE) / k.applies_to) AS missing_pct,
       MAX(100 * CAST(k.failing AS DOUBLE) / k.applies_to) AS worst_day_pct,
       MIN(k.required_minimum) AS required_present,
       SUM(CASE WHEN 100 * CAST(k.failing AS DOUBLE) / k.applies_to > 6 THEN 1 ELSE 0 END)
           AS days_over_6_pct
FROM calendar c
JOIN latest l ON l.delivery_key = c.delivery_key AND l.suite = 'green_trips_landing'
JOIN check_results k
    ON k.run_id = l.run_id AND k.check_id = 'not_null:passenger_count'
GROUP BY c.week
ORDER BY c.week
""")
```

```text
| week       | missing_pct | worst_day_pct | required_present | days_over_6_pct |
|------------|-------------|---------------|------------------|-----------------|
| 2024-11-25 | 2.0         | 2.0           | 0.94             | 0               |
| 2024-12-02 | 3.4         | 4.2           | 0.94             | 0               |
| 2024-12-09 | 4.2         | 5.2           | 0.94             | 0               |
| 2024-12-16 | 4.1         | 5.1           | 0.94             | 0               |
| 2024-12-23 | 2.9         | 4.4           | 0.94             | 0               |
| 2024-12-30 | 3.0         | 4.2           | 0.94             | 0               |
| 2025-01-06 | 3.9         | 4.3           | 0.94             | 0               |
| 2025-01-13 | 4.1         | 5.1           | 0.94             | 0               |
| 2025-01-20 | 3.9         | 5.2           | 0.94             | 0               |
| 2025-01-27 | 3.4         | 4.1           | 0.94             | 0               |
| 2025-02-03 | 5.7         | 6.4           | 0.9              | 3               |
| 2025-02-10 | 5.6         | 7.3           | 0.9              | 1               |
| 2025-02-17 | 4.8         | 5.8           | 0.9              | 0               |
| 2025-02-24 | 6.1         | 7.1           | 0.9              | 3               |
```

**How to read it.** Until February, at most about 5% of the trips of a day had
no passenger count. In February, the share rose, and on seven days it was over
6%: those days would have failed the first requirement, and pass the relaxed
one. The data owner can see that the
problem grows under the relaxed requirement, and can ask the producer for a
date when the meter details come back.

Drawn day by day, the same measure shows when the share rose. The chart
takes the share from the latest landing check of each day, and the share
that the requirement allowed on that day. Each date is text, such as
`2024-12-02`, which the chart reads as a date in UTC, wherever it runs:

```python
daily = sql.execute("""
SELECT CAST(c.file_date AS VARCHAR) AS file_date,
       100 * CAST(k.failing AS DOUBLE) / k.applies_to AS missing_pct,
       100 * (1 - CAST(k.required_minimum AS DOUBLE)) AS allowed_pct
FROM calendar c
JOIN latest l
    ON l.delivery_key = c.delivery_key AND l.suite = 'green_trips_landing'
JOIN check_results k
    ON k.run_id = l.run_id AND k.check_id = 'not_null:passenger_count'
ORDER BY c.file_date
""").collect()
limits = pl.DataFrame({
    "file_date": ["2024-12-02", "2025-02-07"],
    "allowed_pct": [6.0, 10.0],
    "text": ["at most 6% allowed", "relaxed: at most 10%"],
})


def passenger_counts(colors: charts.Colors) -> alt.LayerChart:
    """Draws the share of trips without a passenger count, day by day."""
    days = alt.Chart(daily).encode(
        x=alt.X(
            "utcyearmonthdate(file_date):T",
            title=None,
            axis=alt.Axis(format="%-d %b", tickCount="month"),
            scale=alt.Scale(type="utc"),
        ),
    )
    share = days.mark_line(color=colors.series, strokeWidth=2).encode(
        y=alt.Y("missing_pct:Q", title="Trips without a passenger count (%)"),
    )
    allowed = days.mark_line(
        color=colors.muted,
        strokeDash=[5, 4],
        interpolate="step-after",
    ).encode(y="allowed_pct:Q")
    first_limit = (
        alt
        .Chart(daily)
        .mark_rule(
            color=colors.muted,
            strokeDash=[2, 4],
            opacity=0.6,
        )
        .encode(y=alt.datum(6))
    )
    over = (
        days
        .transform_filter("datum.missing_pct > 6")
        .mark_point(
            color=colors.series,
            filled=True,
            size=60,
            opacity=1,
        )
        .encode(y="missing_pct:Q")
    )
    words = (
        alt
        .Chart(limits)
        .mark_text(
            align="left",
            dy=-8,
            color=colors.muted,
            fontSize=12,
        )
        .encode(
            x="utcyearmonthdate(file_date):T",
            y="allowed_pct:Q",
            text="text:N",
        )
    )
    layers = alt.layer(first_limit, allowed, share, over, words)
    return layers.properties(width=640, height=240)


charts.save(passenger_counts, "passenger-counts")
```

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../assets/charts/passenger-counts-dark.svg">
<img src="../assets/charts/passenger-counts-light.svg" alt="The daily share of trips without a passenger count: about 2 to 5% in December and January, rising in February above the first requirement of at most 6% on seven days, under the relaxed requirement of at most 10%">
</picture>

The dots are the days over 6%. Each of them would have failed the first
requirement, and passes the relaxed one.

### Was old data sent as new?

**Why it matters.** A file with old trips under a new name passes every check
of arrival, format and columns. If no requirement catches it, the consumers
see the trips of one day twice, and miss the trips of another. The data
version of a delivery is the SHA-256 of the data it holds, whatever the file
is called.

```python
query("""
SELECT a.delivery_key AS first_sent, b.delivery_key AS sent_again,
       LEFT(a.delivery_data_version, 19) AS data_version
FROM (SELECT DISTINCT delivery_key, delivery_data_version FROM runs
      WHERE suite = 'green_trips_landing') a
JOIN (SELECT DISTINCT delivery_key, delivery_data_version FROM runs
      WHERE suite = 'green_trips_landing') b
    ON a.delivery_data_version = b.delivery_data_version
    AND a.delivery_key < b.delivery_key
""")
```

```text
| first_sent           | sent_again           | data_version        |
|----------------------|----------------------|---------------------|
| file_date=2025-02-19 | file_date=2025-02-20 | sha256:56bf0a7e31f2 |
```

**How to read it.** The first file of 20 February held the same data as the
file of 19 February. Here the requirement `trips_of_the_day` caught it too.
For data without a date in each row, such as a list of prices, the data
version is the only evidence.

### What do the checks not look at?

**Why it matters.** A requirement that no check states is a blind spot. A
column that the contract agrees on, but that no check looks at, can go wrong
without a failure. The engineers use this list to agree new requirements with
the data owner.

```python
latest_landing = """
    SELECT run_id, delivery_version FROM latest
    WHERE suite = 'green_trips_landing' AND delivery_key = 'file_date=2025-02-28'
"""
unchecked = sql.execute(
    f"""
SELECT e.column_name
FROM expected_columns e
JOIN ({latest_landing}) l USING (delivery_version)
WHERE e.column_name NOT IN (
    SELECT k.column_name
    FROM check_results c JOIN check_columns k USING (check_version)
    WHERE c.run_id IN (SELECT run_id FROM ({latest_landing}))
)
ORDER BY e.ordinal_position
""",
    eager=True,
)
print(f"Columns no check looks at:  {unchecked.height} of 21")
for name in unchecked["column_name"]:
    print(f"  {name}")
```

```text
Columns no check looks at:  13 of 21
  store_and_fwd_flag
  RatecodeID
  trip_distance
  extra
  mta_tax
  tip_amount
  tolls_amount
  ehail_fee
  improvement_surcharge
  total_amount
  payment_type
  trip_type
  congestion_surcharge
```

**How to read it.** The checks look at 8 of the 21 agreed columns: the five
columns of a trip's identity, the fare, the passenger count and the
congestion fee. No check looks at the distance, the tips or the total amount.
A total that does not add up would pass every check.

## Management

### How healthy was the data, week by week?

**Why it matters.** Management decides where to invest: in the producer
relationship, in the team's pipeline, or in more checks. It needs one view of
each week: how often the consumers got their data on time, and how many
incidents the team opened.

```python
query("""
SELECT u.week, COUNT(*) AS due,
       SUM(CASE WHEN u.usable_at <= u.usable_due_at THEN 1 ELSE 0 END) AS on_time,
       COUNT(DISTINCT i.incident) AS incidents
FROM usable u
LEFT JOIN incidents i
    ON CAST(i.opened_at AS DATE) BETWEEN u.week AND u.week + INTERVAL '6 days'
GROUP BY u.week
ORDER BY u.week
""")
```

```text
| week       | due | on_time | incidents |
|------------|-----|---------|-----------|
| 2024-11-25 | 1   | 1       | 0         |
| 2024-12-02 | 7   | 7       | 0         |
| 2024-12-09 | 7   | 6       | 1         |
| 2024-12-16 | 7   | 6       | 1         |
| 2024-12-23 | 7   | 7       | 0         |
| 2024-12-30 | 7   | 5       | 1         |
| 2025-01-06 | 7   | 7       | 0         |
| 2025-01-13 | 7   | 7       | 0         |
| 2025-01-20 | 7   | 6       | 1         |
| 2025-01-27 | 7   | 7       | 0         |
| 2025-02-03 | 7   | 6       | 1         |
| 2025-02-10 | 7   | 4       | 1         |
| 2025-02-17 | 7   | 6       | 1         |
| 2025-02-24 | 5   | 5       | 0         |
```

**How to read it.** The first and the last week of the quarter are partial.
In half of the weeks, the consumers had their trips on time every morning.
The weeks with incidents are the weeks with late mornings. The worst week is
the week of 10 February, when the team's own load failed for three days.
Management can see that the team's pipeline cost more mornings than any
single breach by the producer.

A calendar shows the same quarter one day of trips at a time, and on whose
side each late morning went wrong. The side is that of the first check that
failed: the producer's, when the landing check failed first, and the team's,
when the lake check failed first or no check ran. Each week is named by its
Monday, such as `9 Dec`:

```python
mornings = (
    sql
    .execute("""
SELECT u.file_date, u.week, f.task_id,
       u.usable_at <= u.usable_due_at AS on_time
FROM usable u
LEFT JOIN (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY delivery_key ORDER BY started_at
    ) AS n
    FROM failures
) f ON f.delivery_key = u.delivery_key AND f.n = 1
ORDER BY u.file_date
""")
    .collect()
    .with_columns(
        week_of=pl.col("week").dt.strftime("%-d %b"),
        weekday=pl.col("file_date").dt.strftime("%a"),
        morning=pl
        .when(pl.col("on_time"))
        .then(pl.lit("On time"))
        .when(pl.col("task_id") == "check_landing")
        .then(pl.lit("Late: the producer's side"))
        .otherwise(pl.lit("Late: the team's side")),
    )
)
weeks = mornings["week_of"].unique(maintain_order=True).to_list()
weekdays = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
kinds = ["On time", "Late: the producer's side", "Late: the team's side"]


def late_mornings(colors: charts.Colors) -> alt.Chart:
    """Draws one cell for each day of trips, by week and weekday."""
    return (
        alt
        .Chart(mornings)
        .mark_rect(cornerRadius=3)
        .encode(
            x=alt.X(
                "week_of:O",
                title="Week of",
                sort=weeks,
                axis=alt.Axis(labelAngle=0),
                scale=alt.Scale(paddingInner=0.12),
            ),
            y=alt.Y(
                "weekday:N",
                title=None,
                sort=weekdays,
                scale=alt.Scale(paddingInner=0.12),
            ),
            color=alt.Color(
                "morning:N",
                title=None,
                scale=alt.Scale(
                    domain=kinds,
                    range=[colors.calm, colors.other, colors.series],
                ),
                legend=alt.Legend(orient="top"),
            ),
        )
        .properties(
            width=alt.Step(46),
            height=alt.Step(26),
        )
    )


charts.save(late_mornings, "late-mornings")
```

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../assets/charts/late-mornings-dark.svg">
<img src="../assets/charts/late-mornings-light.svg" alt="A calendar of the quarter's 90 days of trips by week and weekday: six late mornings on the producer's side, spread over December, January and February, and four on the team's side, on 20 January and from 10 to 12 February">
</picture>

The producer's late mornings are spread over the quarter, one or two at a
time. The team's own cluster in one week. That is where a fix in the
pipeline wins back the most mornings.

## Audit

### What exactly ran for one delivery?

**Why it matters.** An auditor, or a consumer who used the data, asks what
happened to the trips of 1 January: which checks ran, under which agreement,
on which file, and with what result. Every record keeps the versions of what
ran and the identity of the data it read.

```python
query("""
SELECT r.started_at, r.task_id, r.try_number, r.status,
       LEFT(r.delivery_version, 12) AS agreement,
       LEFT(r.delivery_data_version, 19) AS data_version,
       COUNT(c.check_id) AS checks
FROM runs r
LEFT JOIN check_results c ON c.run_id = r.run_id AND c.status <> 'not_run'
WHERE r.delivery_key = 'file_date=2025-01-01'
GROUP BY ALL
ORDER BY r.started_at, r.task_id
""")
```

```text
| started_at              | task_id       | try_number | status | agreement    | data_version        | checks |
|-------------------------|---------------|------------|--------|--------------|---------------------|--------|
| 2025-01-02 06:00:00 UTC | check_landing | 1          | failed | aa478e4a4f16 | sha256:c52dcbd05dad | 0      |
| 2025-01-03 14:30:00 UTC | check_landing | 2          | passed | decf0248322c | sha256:c52dcbd05dad | 5      |
| 2025-01-03 14:40:00 UTC | check_lake    | 1          | passed | 3e9976d9103b | sha256:c52dcbd05dad | 5      |
```

**How to read it.** The first attempt ran under the first agreement and
stopped before its checks. The second attempt ran under the new agreement,
on the same data, and its five checks ran. The lake check has its own
delivery version, because its delivery has no expected columns. The data
version is the same in every attempt, so the producer did not change the
file: the team changed the agreement.

## Next

[Report in BigQuery](bigquery.md) and [Report in Snowflake](snowflake.md)
load the same records into a warehouse, and answer the data owner's
questions there.
