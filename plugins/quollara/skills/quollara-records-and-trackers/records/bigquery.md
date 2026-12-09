# Records in BigQuery

A team loads its run records into a BigQuery dataset as the record tables
of `qa.records.to_tables`: `runs`, `delivery_steps`, `check_results`,
`source_files` and the others. Each table is one table of the dataset, with
the same name.

## Setup

Ask the user for these facts, and write them in `[records]`:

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
read-only SQL, such as Google's BigQuery MCP server. Use only tools that
read. Never use a tool that writes data, changes a table, or cancels a job.

## Tasks

To check the setup, list the tables of the dataset, and find the newest
run with `SELECT MAX(started_at) FROM <dataset>.runs`.

To read the records, run read-only SQL on the tables. Filter by `suite`
and `delivery_key` first, as the tables repeat both in each fact. Each
query bills the bytes that it reads, so select only the columns that you
need, and read a table's schema before you query it.
