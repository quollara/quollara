# A dataset's rows in BigQuery

The records say what each check observed. When the data is wrong in a way
that no check covers, the records cannot show it, and the agent reads the
dataset's rows. It also counts there how often a new check would have
fired on past deliveries.

## Setup

Ask the user for these facts, for each dataset whose rows the agent may
read, and write them in `[data.<dataset>]`. `<dataset>` is the dataset's
name in the records, such as `[data.trips_lake]`.

| Key | What it is | Example |
| --- | --- | --- |
| `kind` | Always `bigquery`. | `bigquery` |
| `table` | The table that holds the dataset's rows, with its project and dataset. | `my-project.lake.trips` |

The table must have a column for each part of the delivery key, with the
part's name, such as `file_date`. The identity of the BigQuery MCP server
needs the role BigQuery Data Viewer on the table.

## The MCP server

Use the BigQuery MCP server of the records guide, `records/bigquery.md`,
with the same rules: use only tools that read, and never a tool that
writes data, changes a table, or cancels a job.

## Tasks

| Task | How |
| --- | --- |
| Find what is wrong | Run read-only SQL on `table`, filtered by the delivery key's columns. Read the table's schema first, and select only the columns that you need: each query bills the bytes that it reads. |
| Count how often a check would have fired | For each delivery key of the period, count the rows that the check applies to and the rows that it would fail. Write the rule's condition as its documentation says, with the rows that it skips. Then say on how many delivery keys the check would have failed. |
