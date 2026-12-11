# Records in BigQuery

A team loads its run records into a BigQuery dataset as the 14 record
tables of `qa.records.to_tables`. Each is one table of the dataset, with
the same name.

| Table | What a row holds |
| --- | --- |
| `runs` | One run: its suite, delivery key, times, status and source |
| `delivery_steps` | One step of a run's delivery, with its reason code when it failed |
| `check_results` | One check of a run, with the value it observed and its status |
| `source_files` | One file that a run read, with its digest |
| `source_columns` | One column of the source that a run read |
| `schema_mismatches` | One difference between the columns found and the columns expected |
| `warnings` | One warning that a run gave |
| `engine_jobs` | One piece of work that an engine ran for a run |
| `check_definitions` | One version of a check, as it was declared |
| `check_columns` | One column that a version of a check reads |
| `delivery_definitions` | One version of a delivery's declaration |
| `expected_columns` | One column that a version of a delivery expects |
| `reasons` | One reason code: its step, `code` and `meaning` |
| `mismatch_kinds` | One kind of schema difference, and its meaning |

The dataset can hold other tables beside these, such as the team's own
tables. They are not record tables.

## Setup

Ask the user for these facts, and write them in `[records]`.

| Key | What it is | Example |
| --- | --- | --- |
| `kind` | Always `bigquery`. | `bigquery` |
| `dataset` | The dataset that holds the record tables, with its project. | `my-project.quollara_records` |
| `location` | The location of the dataset. | `US` |

The agent signs in through the BigQuery MCP server, with the identity that
the server uses. That identity needs the role BigQuery Data Viewer on the
dataset and BigQuery Job User on the project.

## The MCP server

Use an MCP server for BigQuery that lists datasets and tables and runs
read-only SQL, such as Google's BigQuery MCP server.

The permission settings allow the tools that read. These are the tools
that list datasets and tables, read a table's schema, and run read-only
SQL. They
deny each tool that writes data, changes a table, or cancels a job. A
BigQuery role that can only read the dataset keeps the same boundary
outside the agent.

## Tasks

To check the setup, list the tables of the dataset, and find the newest
run with `SELECT MAX(started_at) FROM <dataset>.runs`.

To read the records, run read-only SQL on the tables. Filter by `suite`
and `delivery_key` first, as the tables repeat both in each fact. Each
query bills the bytes that it reads, so select only the columns that you
need. Read a table's schema before you query it, and use its column names.

Compute times and counts in the query, so that the result holds the number
that a fact gives. Write a time in the tracker's time zone with
`FORMAT_TIMESTAMP('%d %b %Y, %I:%M %p', started_at, '<time zone>')`. Give
the time between two instants with `TIMESTAMP_DIFF(later, earlier,
MINUTE)`, and the days between two dates with `DATE_DIFF`. When the query
makes a series of dates, such as with `GENERATE_DATE_ARRAY`, count those
dates as days that you expect, not as days that a run observed.
