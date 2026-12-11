# Records in a folder

A team can keep its run records as files in a folder, with one JSON
document for each run, as `qa.report.to_json` writes it. The agent reads the files
itself. No MCP server is needed.

## Setup

Ask the user for these facts, and write them in `[records]`.

| Key | What it is | Example |
| --- | --- | --- |
| `kind` | Always `local`. | `local` |
| `folder` | The folder that holds the record files, relative to the workspace or absolute. | `records` |

## The files

Each file is one run record. Its `schema_version` says the format of the
record. Its `run` object is the run's header, with `run_id`, `suite`,
`delivery_key`, `started_at`, `status` and the delivery's evidence. Its
lists hold the facts of the run, in `delivery_steps`, `checks`,
`source_files`, `source_columns`, `schema_mismatches`, `warnings` and
`engine_jobs`. The definitions of its checks and delivery are in
`check_definitions` and `delivery_definition`.

The folder can hold other files. Read only the JSON files that have
`schema_version` and `run`.

## Tasks

To check the setup, count the record files, and find the newest
`run.started_at`.

To read the records, find the files of a delivery by `run.suite` and
`run.delivery_key`, and order them by `run.started_at`. Read each record
that a finding rests on with the Read tool, one file each. The incident log
numbers each read, so that a fact can cite it and the ticket names the
file. A folder with many records is faster to read as tables. Tell the
user that `qa.records.to_tables` turns the records into the record tables.
