# Quollara user guide

This guide explains each part of Quollara in depth, in the order a run uses
them: where the data is, the rules it must follow, whether each delivery
arrived as agreed, what computes the checks, and what a run gives back. The
[README](../README.md) says why you might use Quollara, and has a quick
start. Read the guide in order to learn the tool step by step, or go
straight to the part you need.

## Get started

[Your first real run](getting-started.md) checks a month of New York taxi
trips from start to finish: where the data is, the checks, the report and
the failing rows. [How it fits together](concepts.md) names the parts of
Quollara, source, rule and check, suite, runtime, delivery and record,
explains what happens during a run, and the promises it keeps.

## Sources

[Sources](sources/README.md) explains where data can come from and how each
source reads it: data in memory, files and folders, files in S3, Cloud
Storage and on SFTP servers, CKAN portals, and tables in BigQuery, Spark,
SQL Server, Trino, PostgreSQL, MySQL and Snowflake. Each source has a page
of its own.

## Rules

[The built-in rules](rules/README.md) lists the fifteen rules, and each rule
has a page of its own that shows how to use it. A check is a rule applied to
your columns. [What every check shares](checks.md) covers the options common
to all of them: tolerance, severity, names, descriptions, missing values,
numbers and patterns. [Testing your checks](testing.md) tries a check on a
few rows you write, before it meets real data, and
[checks on some of the rows](some-rows.md) limits a check, or a whole run,
to the rows a condition selects, such as one day of a growing table.

## Deliveries

[Checking the delivery](delivery.md) decides, before any check, whether a
day's file or partition is there, can be read, has the expected columns and
enough rows, and names each delivery so that its runs can be followed over
time. [Reason codes](reasons.md) lists why a delivery step can fail.

## Runtimes

[Running on another engine](engines.md) runs one suite with Polars and
inside Snowflake, on the same rows, and compares the answers.

## Results

[Results of a run](results.md) explains a run's counts, statuses and errors,
what it records about the data it read, and how to see the failing rows.
[Reports and records](records.md) explains the reports, the JSON record of a
run, and how many records become tables to follow quality over time.

## Analysis

[Analysing records](analysis.md) answers a team's questions from those
tables, query by query, with each result and how to read it.
[A year of records](analysis-taxi.md) answers twelve such questions for
fifteen months of the TLC's taxi trips, from the basic to the advanced, also
[in Snowflake](analysis-snowflake.md) and [in BigQuery](analysis-bigquery.md).

## Advanced

[Conditions](conditions.md) explains how to write a condition of your own
for `Satisfies`, across columns, inside nested values, and with dates and
arithmetic. [Custom rules](custom-rules.md) explains how to write a rule of
your own, and [pipelines](pipelines.md) how to run checks in a scheduled
task and link each run to the pipeline and the engine's work.
