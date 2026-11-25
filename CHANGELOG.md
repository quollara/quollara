# Changelog

## 0.1.0 — unreleased

The first release. It requires Python 3.12 or later.

### Checks

A suite names a dataset and the checks it must pass. Each check comes from
one of fifteen built-in rules: `NotNull`, `Absent`, `Unique`, `InSet`,
`NotInSet`, `Between`, `LengthBetween`, `Matches`, `NotMatches`,
`DateFormat`, `AllOrNone`, `ColumnsEqual`, `ColumnsAscending`, `SumEquals`
and `Satisfies`, which takes a condition of your own across columns, nested
values, dates and arithmetic. A check's own definition, such as a range
whose bounds are reversed, is refused when the check or its suite is
created. Once a run has read the data, a check that names a column the data
does not have, or compares values of the wrong type, is an error for that
check alone, with the reason, and the other checks still run.

Every check can allow some failing rows with a tolerance, can warn instead
of fail with a severity, and can apply to some of the rows with `where=`. A
suite's own `where=` checks only part of a table, such as one day. What
counts as missing is declared once, on the suite, with `missing=`: by
default a value with no value or a floating-point NaN, and with `qa.Missing`
the team's own markers, such as `-999` or `"N/A"`, for every column or for
the columns named.

Each check describes itself in plain words, and `qa.testing.evaluate` shows
what a check does with each of a few rows you write, so you can confirm it
means what you intended before it meets real data.

### Deliveries

`qa.Delivery` decides, before any check runs, whether a day's delivery is
there, can be read, has the expected columns and holds enough rows. Its
adapters cover a partition of a table, a file or a folder per day, with
Hive-style or named layouts, and a file overwritten in place. Each step that
fails says why in words and as a reason code. Every adapter takes the values
its delivery is for, such as `month=`, which name it in the record the same
way whatever the adapter, and each run keeps what arrived: its rows, when its
data was last written and its data version, where the source says them of
the delivery itself.

### Data and engines

The base install reads data you hold in memory, CSV and Parquet files on
disk, at an http(s) URL or in S3 and Cloud Storage, folders of files, and
CKAN open-data portals, and computes the checks with Polars in your
process. The `sftp` extra reads files on an SFTP server. The `bigquery`,
`spark`, `sqlserver`, `trino`, `postgres`, `mysql` and `snowflake` extras
check tables where they live, inside their engine, on one consistent read
for the whole run. Quollara defines what every check computes, and each
engine is tested against that definition; when an engine cannot compute a
check exactly, the check reports an error instead of a different answer. A
source whose extra is missing raises `qa.MissingDependencyError` with the
command that installs it.

Column types are Arrow types on every source. JSON columns, such as
PostgreSQL's `jsonb`, BigQuery's `JSON` and Snowflake's `VARIANT`, are read
as JSON: a check can find where they are missing, and failing rows show them
as text. This release does not compare JSON values or read fields inside
them, so a check that would is an error that says so. A column of a type
Quollara cannot read exactly, such as a PostgreSQL array, never stops a run:
the checks that read it are errors, an expected schema never matches it, and
failing rows leave it out, saying why.

### Results, reports and records

Every run names the runtime that computes it, such as
`qa.run(suite, runtime=PolarsRuntime())`. `qa.run` raises only for arguments
that cannot make a run, before anything is read, and never for a problem
with the data or the engine: the result says what passed, failed or could
not be decided, with typed errors that say which step failed and why. `RunResult.raise_for_failures()` raises
`qa.ChecksFailedError` for a scheduled task that should fail. Results never
hold your rows; `qa.FailingRows` collects the failing rows when you ask for
them.

`qa.report` shows a run as text, HTML or a JSON record. The record keeps
what was read and when, each check's words, counts and version, and the
delivery's findings; `qa.records.validate` checks a saved record against its
schema, and `qa.records.to_tables` turns many records into Arrow tables with
the same columns every time, for analysis over months. Labels passed to
`qa.run` and the engine's job IDs link a run to your pipeline and to the
engine's work.
