# Quollara user guide

This guide explains each part of Quollara in depth. The
[README](../README.md) says why you might use it, and has a quick start.

## Start here

[Your first real run](getting-started.md) checks a month of New York taxi
trips from start to finish: where the data is, the checks, the report and the
failing rows. [How it fits together](concepts.md) names the parts of
Quollara, explains what happens during a run, and the promises it keeps.

## Checks

[The built-in rules](rules/README.md) lists every rule, and each rule has a
page of its own that shows how to use it. [What every check shares](checks.md)
covers the options and behavior common to all rules: tolerance, severity,
names, descriptions, missing values, numbers and patterns.

[Checks on some of the rows](some-rows.md) limits a check, or a whole run, to
the rows a condition selects, such as one day of a growing table.
[Checking the delivery](delivery.md) decides, before any check, whether a
day's file or partition is there, can be read, has the expected columns and
enough rows.
[Conditions](conditions.md) explains how to write a condition of your own for
`Satisfies`, across columns, inside nested values, and with dates and
arithmetic.

## Data

[Sources](sources/README.md) explains where data can come from and how each
source reads it: data in memory, files and folders, CKAN portals, and tables
in BigQuery, Snowflake, SQL Server, PostgreSQL, MySQL, Trino and Spark.
[Running on another engine](engines.md) runs one suite with Polars and
inside Snowflake, on the same rows, and compares the answers.

## What a run gives back

[Results](results.md) explains a run's counts, statuses and errors, what it
records about the data it read, and how to see the failing rows.
[Reports and records](records.md) explains the reports, the JSON record of a
run, and how many records become tables to follow quality over time.
[Analysing records](analysis.md) answers a team's questions from those
tables, query by query, with each result and how to read it, and
[a year of records](analysis-taxi.md) answers twelve such questions for
fifteen months of the TLC's taxi trips, also
[in Snowflake](analysis-snowflake.md) and [in BigQuery](analysis-bigquery.md). [Reason codes](reasons.md) lists why a delivery step
can fail.

## Beyond the basics

[Pipelines](pipelines.md) explains how to run checks in a scheduled task and
link each run to the pipeline and the engine's work. [Custom rules](custom-rules.md)
explains how to write a rule of your own, and [testing your checks](testing.md)
how to try a check on a few rows before it meets real data.
