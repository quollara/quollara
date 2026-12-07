# Record tables

`qa.records.to_tables` converts decoded records into fourteen typed Arrow
tables. Convert records after the application saves them, then load or query
the tables. Use run IDs for attempts and version keys for declarations. This
preserves retries while keeping shared definitions once.

## Records as tables

Convert two attempts and include one record twice.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({"id": [1, None]})
suite = qa.Suite("orders", dataset=source, checks=[qa.rules.NotNull("id")])
first, retry = [
    qa.run(suite, runtime=PolarsRuntime()).to_dict() for _ in range(2)
]
tables = qa.records.to_tables([first, retry, first])
print(f"Tables:             {len(tables)}")
print(f"Runs:               {tables['runs'].num_rows}")
print(f"Check definitions:  {tables['check_definitions'].num_rows}")
```

```text
Tables:             14
Runs:               2
Check definitions:  1
```

## Definitions and facts

Join an outcome to the definition used in that attempt.

```python
checks = tables["check_results"].select([
    "check_id",
    "check_version",
    "status",
])
definitions = tables["check_definitions"].select([
    "check_version",
    "rule_type",
])
joined = checks.join(definitions, keys="check_version")
print("Check results with their rule type:")
for row in joined.select(["check_id", "status", "rule_type"]).to_pylist():
    print(f"  {row}")
empty = qa.records.to_tables([])
same = empty["runs"].schema == tables["runs"].schema
print(f"No records, same columns:  {same}")
```

```text
Check results with their rule type:
  {'check_id': 'not_null:id', 'status': 'failed', 'rule_type': 'not_null'}
  {'check_id': 'not_null:id', 'status': 'failed', 'rule_type': 'not_null'}
No records, same columns:  True
```

Facts repeat run_id, suite, delivery_key and started_at. Definition tables have
version keys. The catalogues supply meanings even for an empty input. Join
delivery_steps to reasons on step and code, and schema_mismatches to
mismatch_kinds on kind.

| Table | One row per | Key |
| --- | --- | --- |
| `runs` | run | `run_id` |
| `delivery_steps` | step of a run's delivery | `run_id`, `step` |
| `check_results` | check in a run | `run_id`, `check_id` |
| `source_files` | file of the run's source; none for a table | `run_id`, `location` |
| `source_columns` | column the run read | `run_id`, `column_name` |
| `schema_mismatches` | difference from the expected columns | `run_id`, `kind`, `column_name` |
| `warnings` | warning of a run | `run_id`, `position` |
| `engine_jobs` | piece of work an engine ran for a run | `run_id`, `position` |
| `check_definitions` | version of a check | `check_version` |
| `check_columns` | column a check version reads, its `where=` included | `check_version`, `column_name` |
| `delivery_definitions` | version of a delivery's declaration | `delivery_version` |
| `expected_columns` | column a delivery version expects | `delivery_version`, `column_name` |
| `reasons` | reason code | `step`, `code` |
| `mismatch_kinds` | kind of schema mismatch | `kind` |

Timestamps use UTC with microsecond precision. Counts are integers. Measured
and required values retain their exact text and type. Maps such as labels,
slice and details become JSON text with sorted keys. Error fields use the
`error_` prefix. Repeated identical documents collapse within one call.
Conflicting documents with one run ID or conflicting definitions with one
version raise ValueError.

## Loading the tables into a warehouse

1. Validate incoming records and convert them as one batch.
2. Select previously unseen run IDs against your stored runs.
3. Append all facts for those IDs and their run headers in one transaction.
4. Merge definitions by their version keys and refresh the two catalogues.

Use the table keys to make concurrent loads idempotent. Conversion only
deduplicates its input batch. [Report](incident-loop/report.md) joins these
tables to the team's calendar and incidents, and [Report in
BigQuery](incident-loop/bigquery.md) and [Report in
Snowflake](incident-loop/snowflake.md) load them into a warehouse.
