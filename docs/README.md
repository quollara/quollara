# Quollara user guide

This guide follows the data incident loop that the [README](../README.md)
describes. Each step below links the pages that support it.
[Concepts](concepts.md) explains the parts of Quollara and how they fit
together. [The data incident loop](incident-loop/README.md) follows one team
through every step, on a quarter of green taxi trips.

## Detect

- [Run a first suite](concepts.md#a-first-run). Check two requirements on a few orders, and read the result.
- [Declare a suite](suites/README.md). Put a dataset's requirements in one place, with a version.
- [Run a suite](suites/run.md). Check the data, load the failing rows, and label the run.
- [Connect a source](sources/README.md). Choose a file, folder, frame or database table.
- [Choose a runtime](runtimes/README.md). Compute the checks in Python or in the warehouse that holds the data.
- [Check a delivery](deliveries/README.md). Check a data delivery against its contract with the producer.
- [Choose a rule](rules/README.md). Write a business requirement as a check on a column or a group of fields.
- [Write a condition](conditions/README.md). Check a requirement across columns, and [select the rows](conditions/select-rows.md) a check applies to.
- [Learn the intermediate representation (IR)](conditions/ir.md). See how one condition gives the same answer on every runtime.
- [Run a suite from a DAG](scheduled/run-from-a-dag.md). Save the record, then fail the task when a check fails.
- [Check a delivery on schedule](scheduled/on-schedule.md). Try again while a delivery is late, and fail at once when its data breaks a check.

## Triage

- [Read a result](results.md). Tell a failed delivery from a failed requirement and from a check that could not run.
- [Compare the landed and loaded data](incident-loop/incident.md#trips-loaded-twice). Check a delivery where it lands and after your pipeline loads it, to tell the producer's fault from your own.

## Diagnose

- [Look up a reason](reasons.md). Find why a delivery step failed, with its details.
- [Find a failing row](results.md#failing-rows). Collect the rows that broke a requirement.
- [Know what the run read](runtimes/held-read.md). See how the run held its read, and what identifies the data it checked.

## Resolve

- [Show a report](reports.md). Share the full account of a run as text, HTML or JSON.
- [Save a run record](records.md). Keep the evidence of each attempt under its delivery.

## Prevent

- [Test a check](testing.md). Try a check on rows you write before it goes live.
- [Set check options](checks.md). Agree with the data owner on tolerable exceptions, severity and wording.
- [Write a custom rule](custom-rules.md). Add a rule of your own when the built-in rules and conditions are not enough.

## Report

- [Report on a quarter](incident-loop/report.md). Answer the questions of operations, data owners, engineers, management and audit from saved records, joined with your calendar and incidents.
- [Report in BigQuery](incident-loop/bigquery.md) or [in Snowflake](incident-loop/snowflake.md). Load the records into your warehouse, and answer the same questions there.
- [Load records into a warehouse](record-tables.md). Turn records into tables and join them with your own data.

## Look up a name

The [API reference](reference/README.md) lists every public name with its
signature and arguments. It is made from the code, so it matches the
installed version.
