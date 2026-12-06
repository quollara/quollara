# Example: a year of taxi deliveries

<!-- live -->

This case study checks fifteen historical months of New York green taxi trips,
from January 2024 through March 2025. It compares the published files, a
reconstructed team table and the public taxi-zone lookup. All three sources run
locally with Polars.

Use the records to investigate schema drift, a suspected resend or differences
after loading. The calendar and data contract are assumptions for this study.
The observations date from the retrospective run. Historical arrival receipts
would be needed to measure publication timeliness.

## The setup

Identify the monthly trip files and the shared zone lookup.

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

## Monthly agreement

Define the schema and row requirements in effect for each month.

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
            "lpep_pickup_datetime",
            first,
            last,
            mostly=0.99,
            name="trips_in_the_month",
        ),
    ]
```

## Three assets

Declare the file, the loaded partition and the zone lookup separately.

```python
def tlc_file(month: date) -> qa.Suite:
    """The TLC's file for a month, checked at observation time."""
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
        delivery=qa.Delivery(
            availability=qa.delivery.TablePartition(month=month)
        ),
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

## Reconstructed load

Load the months independently of the file checks.

```python
def load_team_table(months: list[date]) -> qa.sources.InMemory:
    """Every month's trips in one table, with the month each came in."""
    loaded = []
    for month in months:
        rows = pq.read_table(io.BytesIO(urlopen(trips_url(month)).read()))
        loaded.append(
            rows.append_column("month", pa.array([month] * rows.num_rows))
        )
    return qa.sources.InMemory(
        pa.concat_tables(loaded, promote_options="default"),
        name="green_trips",
    )
```

## Monthly attempts

Run the three suites for one month, then repeat for the rest of the calendar.

```python
def run_month(table: Dataset, month: date) -> list[dict]:
    """Runs the month's three suites and returns their records."""
    suites = (tlc_file(month), team_table(table, month), zone_list(month))
    return [
        qa.run(suite, runtime=PolarsRuntime()).to_dict() for suite in suites
    ]


green_trips = load_team_table(MONTHS)
records = run_month(green_trips, MONTHS[0])
for month in MONTHS[1:]:
    records.extend(run_month(green_trips, month))
print(f"Records:  {len(records)}")
```

```text
Records:  45
```

## Evidence and calendar

Convert attempts to tables and retain one latest attempt per suite and delivery
for the comparisons.

```python
tables = qa.records.to_tables(records)
sql = pl.SQLContext({
    name: pl.from_arrow(table) for name, table in tables.items()
})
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

```python
sql.register(
    "latest",
    sql.execute("""
SELECT * EXCLUDE (attempt) FROM (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY suite, delivery_key ORDER BY started_at DESC, run_id DESC
    ) AS attempt FROM runs
) WHERE attempt = 1
"""),
)
for name in ("delivery_steps", "schema_mismatches", "check_results"):
    sql.register(
        "latest_" + name,
        sql.execute(
            f"SELECT * FROM {name} WHERE run_id IN (SELECT run_id FROM latest)"
        ),
    )
```

```python
def due_date(month: date) -> date:
    """Eight weeks after the month ends."""
    next_month = (month + timedelta(days=32)).replace(day=1)
    return next_month + timedelta(weeks=8)


expected = pl.DataFrame([
    {"suite": suite, "delivery_key": f"month={month}", "due": due_date(month)}
    for suite in ("tlc_green_trips", "green_trips_table", "taxi_zones")
    for month in MONTHS
])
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

The zone lookup URL is shared across all months. Its SHA-256 in this study was
`1a99e105092230f8620f301edcca7f80d3080642ff404d28ed957d3fa222c8ed`. These reads
identify the available lookup at run time. They cannot reconstruct fifteen
historical lookup versions. Use the [record table keys](record-tables.md) to
join facts to definitions.

## 1. Latest state of each asset

Select the most recent month for each asset. For these fixed-format keys, text
order is calendar order. Inspect delivery, check and operational outcomes when
a run needs attention.

```python
query("""
SELECT suite, delivery_key, status, delivery_status
FROM (
    SELECT
        *,
        ROW_NUMBER() OVER (PARTITION BY suite ORDER BY delivery_key DESC) AS newest
    FROM latest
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

## 2. Expected deliveries observed

Join the expected calendar to availability evidence. Keep expected deliveries
in the denominator even if the job never checked them.

```python
query("""
SELECT
    e.suite,
    COUNT(*) AS expected,
    COUNT(s.run_id) AS observed_present
FROM expected e
LEFT JOIN latest_delivery_steps s
    ON s.suite = e.suite
    AND s.delivery_key = e.delivery_key
    AND s.step = 'availability'
    AND s.status = 'passed'
GROUP BY e.suite
ORDER BY e.suite
""")
```

```text
| suite             | expected | observed_present |
|-------------------|----------|------------------|
| green_trips_table | 15       | 15               |
| taxi_zones        | 15       | 15               |
| tlc_green_trips   | 15       | 15               |
```

## 3. Reported write dates

Compare the reported write date with the assumed publication deadline. January
2025’s observed write date was 23 April against a model deadline of 29 March. A
historical download cannot establish when the file first arrived.

```python
query("""
SELECT
    e.delivery_key,
    e.due,
    CAST(r.delivery_written_at AS DATE) AS written,
    CAST(r.delivery_written_at AS DATE) <= e.due AS written_by_due
FROM expected e
JOIN latest r
    ON r.suite = e.suite
    AND r.delivery_key = e.delivery_key
WHERE e.suite = 'tlc_green_trips'
ORDER BY e.delivery_key
""")
```

```text
| delivery_key     | due        | written    | written_by_due |
|------------------|------------|------------|----------------|
| month=2024-01-01 | 2024-03-28 | 2024-03-21 | true           |
| month=2024-02-01 | 2024-04-26 | 2024-04-19 | true           |
| month=2024-03-01 | 2024-05-27 | 2024-05-22 | true           |
| month=2024-04-01 | 2024-06-26 | 2024-06-20 | true           |
| month=2024-05-01 | 2024-07-27 | 2024-07-18 | true           |
| month=2024-06-01 | 2024-08-26 | 2024-08-20 | true           |
| month=2024-07-01 | 2024-09-26 | 2024-09-18 | true           |
| month=2024-08-01 | 2024-10-27 | 2024-10-23 | true           |
| month=2024-09-01 | 2024-11-26 | 2024-11-20 | true           |
| month=2024-10-01 | 2024-12-27 | 2024-12-18 | true           |
| month=2024-11-01 | 2025-01-26 | 2025-01-17 | true           |
| month=2024-12-01 | 2025-02-26 | 2025-02-21 | true           |
| month=2025-01-01 | 2025-03-29 | 2025-04-23 | false          |
| month=2025-02-01 | 2025-04-26 | 2025-04-23 | true           |
| month=2025-03-01 | 2025-05-27 | 2025-05-21 | true           |
```

## 4. Delivery requirements

Inspect the failed step and the individual schema differences. The model
contract accepts the additional fee column from February 2025.

```python
query("""
SELECT suite, delivery_key, step, reason, message
FROM latest_delivery_steps
WHERE status = 'failed'
ORDER BY delivery_key, suite
""")
```

```text
| suite           | delivery_key     | step            | reason           | message                         |
|-----------------|------------------|-----------------|------------------|---------------------------------|
| tlc_green_trips | month=2025-01-01 | expected_schema | columns_mismatch | extra column cbd_congestion_fee |
```

```python
query("""
SELECT suite, delivery_key, kind, column_name, observed
FROM latest_schema_mismatches
ORDER BY delivery_key
""")
```

```text
| suite           | delivery_key     | kind         | column_name        | observed |
|-----------------|------------------|--------------|--------------------|----------|
| tlc_green_trips | month=2025-01-01 | column_extra | cbd_congestion_fee | double   |
```

## 5. How did a check do, month by month?

Compare the same check across the public file and the loaded table. A missing
measurement can mean that the schema check stopped row checks.

```python
query("""
SELECT
    delivery_key,
    MAX(CASE WHEN suite = 'tlc_green_trips' THEN failing END) AS in_the_file,
    MAX(CASE WHEN suite = 'green_trips_table' THEN failing END) AS in_the_table
FROM latest_check_results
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

## 6. Failed deliveries and run errors

Count delivery failures separately from failed runs and operational errors. A
run can fail a row requirement after its delivery passed.

```python
query("""
SELECT
    suite,
    COUNT(*) AS deliveries,
    SUM(CASE WHEN delivery_status = 'failed' THEN 1 ELSE 0 END) AS delivery_failed,
    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS run_failed,
    SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS run_errors
FROM latest
GROUP BY suite
ORDER BY run_failed DESC, suite
""")
```

```text
| suite             | deliveries | delivery_failed | run_failed | run_errors |
|-------------------|------------|-----------------|------------|------------|
| tlc_green_trips   | 15         | 1               | 1          | 0          |
| green_trips_table | 15         | 0               | 0          | 0          |
| taxi_zones        | 15         | 0               | 0          | 0          |
```

## 7. Changes between consecutive months

Compare each month with its preceding month. A later month passing under a
revised agreement leaves the earlier month’s outcome intact.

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
    FROM latest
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

## 8. Data versions and volume

Compare file versions together with their fingerprint coverage. A byte digest
identifies file contents. Use row counts to inspect volume for a table
partition.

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
    FROM latest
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

```python
query("""
SELECT
    delivery_key,
    delivery_rows,
    delivery_rows - LAG(delivery_rows)
        OVER (PARTITION BY suite ORDER BY delivery_key) AS change
FROM latest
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

## 9. Trips outside the named month

Compare pickup timestamps with the calendar month encoded in the delivery. This
can uncover a mislabeled file whose schema still matches.

```python
query("""
SELECT
    delivery_key,
    MAX(CASE WHEN suite = 'tlc_green_trips' THEN failing END) AS in_the_file,
    MAX(CASE WHEN suite = 'green_trips_table' THEN failing END) AS in_the_table
FROM latest_check_results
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

Test a hypothetical resend by applying February’s schema and calendar bounds to
January’s bytes.

```python
resent = qa.Suite(
    "tlc_green_trips",
    dataset=qa.sources.File(trips_url(date(2025, 1, 1))),
    delivery=qa.Delivery(
        availability=qa.delivery.File(month=date(2025, 2, 1)),
        expected_schema=agreed_columns(date(2025, 2, 1)),
    ),
    checks=trip_checks(date(2025, 2, 1)),
)
outcome = qa.run(resent, runtime=PolarsRuntime()).check("trips_in_the_month")
print(f"Status:   {outcome.status.value}")
print(f"Message:  {outcome.message}")
```

```text
Status:   failed
Message:  48289 of 48326 values are outside [2025-02-01 00:00:00, 2025-02-28 23:59:59.999999]; values range from 2024-12-25 23:13:15 to 2025-02-05 18:46:24
```

## 10. Public file and loaded partition

Join the two assets for the same month. The reconstructed loader accepts input
independently of the public file’s delivery outcome.

```python
query("""
SELECT
    f.delivery_key,
    f.delivery_status AS tlc_file,
    t.delivery_status AS team_table,
    t.status AS team_table_checks
FROM latest f
JOIN latest t ON t.delivery_key = f.delivery_key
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

## 11. Undecided checks and column coverage

Inspect stopped_by for NOT_RUN and the error fields for ERROR. To find declared
coverage, use the expected schema and check versions from the same selected
attempt.

```python
query("""
SELECT suite, delivery_key, check_id, status, stopped_by, error_type
FROM latest_check_results
WHERE status IN ('not_run', 'error')
ORDER BY suite, delivery_key, position
""")
```

```text
| suite           | delivery_key     | check_id                 | status  | stopped_by      | error_type |
|-----------------|------------------|--------------------------|---------|-----------------|------------|
| tlc_green_trips | month=2025-01-01 | not_null:passenger_count | not_run | expected_schema | null       |
| tlc_green_trips | month=2025-01-01 | between:fare_amount      | not_run | expected_schema | null       |
| tlc_green_trips | month=2025-01-01 | one_record_per_trip      | not_run | expected_schema | null       |
| tlc_green_trips | month=2025-01-01 | trips_in_the_month       | not_run | expected_schema | null       |
```

```python
query("""
SELECT e.column_name
FROM expected_columns e
WHERE e.delivery_version IN (
        SELECT delivery_version FROM latest
        WHERE suite = 'tlc_green_trips' AND delivery_key = 'month=2025-03-01')
    AND e.column_name NOT IN (
        SELECT k.column_name
        FROM check_columns k JOIN latest_check_results c USING (check_version)
        WHERE c.suite = 'tlc_green_trips' AND c.delivery_key = 'month=2025-03-01')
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

## 12. Check definition changes

Count distinct check versions per ID. A monthly date bound changes the
definition even when the business policy stays the same. Inspect the fields
before attributing a change in outcome.

```python
query("""
SELECT suite, check_id, COUNT(DISTINCT check_version) AS versions
FROM latest_check_results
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

For separate first-observed and first-passed deadline measures, see [Measure
delivery SLOs](analysis.md). The [Snowflake](analysis-snowflake.md) and
[BigQuery](analysis-bigquery.md) pages preserve the corresponding warehouse
runs.
