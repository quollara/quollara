# Query records in BigQuery

This case study queries Quollara record tables in BigQuery. Polars checked the public TLC files. The warehouse checked the team's monthly trips partition.
The captured output comes from 24 November 2026 and covers January 2024 through March 2025. It describes a retrospective reconstruction.

Use these questions to investigate the source of a monthly failure alongside the team's warehouse data.
For retry-safe queries and the meaning of each comparison, see [Example: a year of taxi deliveries](analysis-taxi.md).

## Prerequisites

Use the imports, MONTHS, schema, trip checks and three suite factories from the [local setup](analysis-taxi.md#the-setup).

The original session used the BigQuery extra, Application Default Credentials and GOOGLE_CLOUD_PROJECT. The US dataset quollara_docs held green_trips_monthly, partitioned by month. The load used DATETIME for zone-free times and BigQuery integer fields map to int64. The cap applies to each job.

<!-- skip: needs a Google Cloud project and credentials -->
```python
import os

from quollara.runtimes.bigquery import BigQueryRuntime

project = os.environ["GOOGLE_CLOUD_PROJECT"]  # the project that runs the jobs
warehouse = qa.sources.BigQuery(
    project=project,
    location="US",
    maximum_bytes_billed=100 * 1024**2,
)
green_trips = warehouse.table(f"{project}.quollara_docs.green_trips_monthly")


def run_month(table: Dataset, month: date) -> list[dict]:
    """Runs the month's suites: the table in BigQuery, the files in Polars."""
    runs = (
        (tlc_file(month), PolarsRuntime()),
        (team_table(table, month), BigQueryRuntime()),
        (zone_list(month), PolarsRuntime()),
    )
    return [
        qa.run(suite, runtime=runtime).to_dict() for suite, runtime in runs
    ]


records = [
    record for month in MONTHS for record in run_month(green_trips, month)
]
print(f"Records:  {len(records)}")
```

```text
Records:  45
```

## Record tables

Load the fourteen tables from `qa.records.to_tables(records)` into the same schema or dataset before issuing the analysis queries.

The client sets the default dataset and a per-job byte cap. The query helper sends the displayed GoogleSQL directly. See [Loading the tables into a warehouse](record-tables.md#loading-the-tables-into-a-warehouse).

<!-- skip: needs a Google Cloud project and credentials -->
```python
from google.cloud import bigquery

client = bigquery.Client(project=project, location="US")
config = bigquery.QueryJobConfig(
    default_dataset=f"{project}.quollara_docs",
    maximum_bytes_billed=100 * 1024**2,
)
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
    client.query(text, job_config=config).result()


def query(text: str) -> None:
    """Prints a query's result as a table."""
    print(pl.from_arrow(client.query(text, job_config=config).to_arrow()))


query("SELECT suite, COUNT(*) AS runs FROM runs GROUP BY suite ORDER BY suite")
```

```text
| suite             | runs |
|-------------------|------|
| green_trips_table | 15   |
| taxi_zones        | 15   |
| tlc_green_trips   | 15   |
```

## Expected calendar

Use the study’s three assets and assumed due dates to interpret the saved results.

<!-- skip: needs a Google Cloud project and credentials -->
```python
execute(f"""
CREATE OR REPLACE VIEW `{project}.quollara_docs.expected` AS
SELECT
    suite,
    CONCAT('month=', CAST(month AS STRING)) AS delivery_key,
    DATE_ADD(DATE_ADD(month, INTERVAL 1 MONTH), INTERVAL 8 WEEK) AS due
FROM UNNEST(GENERATE_DATE_ARRAY('2024-01-01', '2025-03-01', INTERVAL 1 MONTH)) AS month
CROSS JOIN UNNEST(['tlc_green_trips', 'green_trips_table', 'taxi_zones']) AS suite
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

## 1. Latest state of each asset

Select the most recent month for each asset. For these fixed-format keys, text order is calendar order. Inspect delivery, check and operational outcomes when a run needs attention. The captured table has one attempt per asset and month.

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT suite, delivery_key, status, delivery_status
FROM runs
WHERE TRUE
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

## 2. Expected deliveries observed

Join the expected calendar to availability evidence. Keep expected deliveries in the denominator even if the job never checked them. With retries, select one observation per expected delivery before joining. The captured join assumes one attempt.

<!-- skip: needs a Google Cloud project and credentials -->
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

## 3. Reported write dates

Compare the reported write date with the assumed publication deadline. January 2025’s observed write date was 23 April against a model deadline of 29 March. A historical download cannot establish when the file first arrived.

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT
    e.delivery_key,
    e.due,
    DATE(r.delivery_written_at) AS written,
    DATE(r.delivery_written_at) <= e.due AS on_time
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

## 4. Delivery requirements

Inspect the failed step and the individual schema differences. The model contract accepts the additional fee column from February 2025.

<!-- skip: needs a Google Cloud project and credentials -->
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

<!-- skip: needs a Google Cloud project and credentials -->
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

## 5. How did a check do, month by month?

Compare the same check across the public file and the loaded table. A missing measurement can mean that the schema check stopped row checks.

<!-- skip: needs a Google Cloud project and credentials -->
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

## 6. Failed deliveries and run errors

The saved counts use one run per asset and month. With retries, select a representative attempt first and count ERROR separately from FAILED.

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT
    suite,
    COUNT(*) AS deliveries,
    COUNTIF(delivery_status = 'failed') AS delivery_failed,
    COUNTIF(status = 'failed') AS run_failed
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

## 7. Changes between consecutive months

Compare each month with its preceding month. A later month passing under a revised agreement leaves the earlier month’s outcome intact.

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT
    suite,
    delivery_key,
    LAG(status) OVER (PARTITION BY suite ORDER BY delivery_key) AS previous_status,
    status,
    SUBSTR(delivery_version, 1, 12) AS agreement
FROM runs
WHERE TRUE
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

## 8. Data versions and volume

Compare file versions together with their fingerprint coverage. A byte digest identifies file contents. Use row counts to inspect volume for a table partition.

<!-- skip: needs a Google Cloud project and credentials -->
```python
query("""
SELECT
    suite,
    COUNT(*) AS deliveries,
    COUNT(delivery_data_version) AS with_a_version,
    COUNTIF(delivery_data_version = previous) AS same_as_previous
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

<!-- skip: needs a Google Cloud project and credentials -->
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

## 9. Trips outside the named month

Compare pickup timestamps with the calendar month encoded in the delivery. This can uncover a mislabeled file whose schema still matches.

<!-- skip: needs a Google Cloud project and credentials -->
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

## 10. Public file and loaded partition

Join the two assets for the same month. The reconstructed loader accepts input independently of the public file’s delivery outcome.

<!-- skip: needs a Google Cloud project and credentials -->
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

## 11. Undecided checks and column coverage

Inspect stopped_by for NOT_RUN and the error fields for ERROR. To find declared coverage, use the expected schema and check versions from the same selected attempt. The saved coverage query includes all check versions seen for the suite. Use the local case study for coverage at a single attempt.

<!-- skip: needs a Google Cloud project and credentials -->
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

<!-- skip: needs a Google Cloud project and credentials -->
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

## 12. Check definition changes

Count distinct check versions per ID. A monthly date bound changes the definition even when the business policy stays the same. Inspect the fields before attributing a change in outcome.

<!-- skip: needs a Google Cloud project and credentials -->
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

## Job usage

In the 24 November 2026 capture, the fifteen partition checks used 45 jobs and billed 300 MiB. The calendar view and analysis queries billed another 190 MiB. Use the recorded job IDs to reconcile this workload with job history.
