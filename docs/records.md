# Reports and records

Every run can be shown as a report, and kept as a record. The record is a JSON
document that holds everything the reports show, so a report can be made again
from a saved record, without the data or the suite. Many records become tables
for analysis.

The examples on this page use the quick start's checks:

```python
import json

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3, None],
        "quantity": [5, 2, 250, 1],
        "status": ["new", "paid", "lost", "paid"],
    },
    name="orders",
)
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[
        qa.rules.NotNull("order_id"),
        qa.rules.Between("quantity", 1, 100),
        qa.rules.InSet("status", ["new", "paid", "shipped"]),
    ],
)
result = qa.run(suite, runtime=PolarsRuntime())
```

## Reports

```python
qa.report.show(result)              # a terminal, a log, or HTML in a notebook
text = qa.report.to_text(result)    # the same, as plain text for a logger
data = qa.report.to_json(result)    # the record, a versioned JSON document
page = qa.report.to_html(result)    # one self-contained HTML page
```

A report reads from top to bottom: the suite and its status, then the
sections Summary, Data, Checks and Run. Each problem is shown once, in the
section it concerns. A check's error is under Checks. The run's error is under
Data if the run stopped while reading, and under Run otherwise, with its type,
the part that raised it, and the class of the original error.

Under Checks, each check shows its status, its ID and its sentence, then what
it observed and what it required. A share is shown as a percentage, and what a
check required as a range, such as `≥ 98%`, `10 to 20`, or `100%`. A check
that skipped rows because a value was missing says so under its sentence, such
as `177 rows skipped: status is missing`, whether it passed or not.

In a notebook, a result alone in a cell shows the HTML report. The HTML page
loads nothing and runs no JavaScript, so you can attach or archive it. The
source of the data is a link in terminals and in HTML.

## The record of a run

Each run gives one JSON document, also when it could not read its data. Its
`schema_version` is the version of the document's format, `1`. Its `run`
holds the run's ID, suite, status, times, the rows read, the part of the data
it checked, where the data came from, and the run's error. The part checked is
`where`, in words, and `slice`, as values: each column's exact text, such as
`{"day": "2026-10-27"}`, with its type in `slice_types`, `{"day": "date"}`
(see [checks on some of the rows](some-rows.md#the-record-of-the-rows-asked-for)).
Its `labels` are those you gave `run()`, or `{}`, and its `missing` what
counted as missing besides no value: the kinds for every column, such as
`not_a_number`, and each column's own markers (see
[what counts as missing](checks.md#what-counts-as-missing)). The source's facts are in
`run` under `source_`, and the delivery's under `delivery_`, for a suite with
a `delivery=` (see [checking the delivery](delivery.md#the-record-of-a-delivery)).

The rest are lists of lines. `delivery_steps` has one line per step of the
delivery, `source_files` one per file of the source, with its digest,
`source_columns` one per column read, and `schema_mismatches` one per way the
columns differ from those expected. `checks` has one entry per check, with
its counts, what it observed and required, its words, what stopped it and its
error. `warnings` has one entry per warning, and `engine_jobs` one per piece
of work the engine ran for the run, in the order sent. `check_definitions`
holds each check's definition once, and `delivery_definition` the delivery's.
Each line carries the run's `run_id`, so it keeps its run when the document
is split into tables. A value that is not known is `null`; it never becomes
zero.

```python
from pathlib import Path

# Save the document wherever your application keeps run history.
Path("run.json").write_text(qa.report.to_json(result), encoding="utf-8")

# Later, without the dataset or the suite:
saved = json.loads(Path("run.json").read_text(encoding="utf-8"))
qa.records.validate(saved)
Path("report.html").write_text(qa.report.to_html(saved), encoding="utf-8")
print(saved["schema_version"], saved["run"]["status"])
```

```text
1 failed
```

Every report takes a result or a saved document, and shows the same report. A
document is validated first, and a `ValueError` names the field that is wrong,
never its value. Nothing is read from the source again.
`qa.records.schema()` returns the JSON Schema every document follows.

## Records as tables

`qa.records.to_tables()` turns many saved documents into Arrow tables, the
same tables every time, so they can be appended to a warehouse and queried
over months. [Analysing records](analysis.md) answers a team's questions
with them, query by query, and [a year of records](analysis-taxi.md) does it
for fifteen months of the TLC's taxi trips, also in
[Snowflake](analysis-snowflake.md) and [BigQuery](analysis-bigquery.md).

```python
tables = qa.records.to_tables([saved])
for name, table in tables.items():
    print(f"{name}: {table.num_rows} rows")
```

```text
runs: 1 rows
delivery_steps: 0 rows
check_results: 3 rows
source_files: 0 rows
source_columns: 3 rows
schema_mismatches: 0 rows
warnings: 0 rows
engine_jobs: 0 rows
check_definitions: 3 rows
check_columns: 3 rows
delivery_definitions: 0 rows
expected_columns: 0 rows
reasons: 17 rows
mismatch_kinds: 5 rows
```

The tables follow one model. `runs` has one row per run: when it ran, how it
ended, the source it read under `source_`, and the delivery it checked under
`delivery_`, since a run reads one source and checks at most one delivery.
The facts have one row per thing a run saw or decided, and every fact
repeats its run's `run_id`, `suite`, `delivery_key` and `started_at`, so a
question about one asset or one day reads one table, and a warehouse can
partition every fact by date on its own. The dimensions describe what was
declared, one row per version, shared by every run that used it. Two
catalogues come with Quollara: `reasons`, why a delivery step failed, and
`mismatch_kinds`, how columns can differ from those expected.

```mermaid
erDiagram
    runs ||--o{ delivery_steps : "run_id"
    runs ||--o{ check_results : "run_id"
    runs ||--o{ source_files : "run_id"
    runs ||--o{ source_columns : "run_id"
    runs ||--o{ schema_mismatches : "run_id"
    runs }o--o| delivery_definitions : "delivery_version"
    delivery_definitions ||--o{ expected_columns : "delivery_version"
    check_results }o--|| check_definitions : "check_version"
    check_definitions ||--o{ check_columns : "check_version"
    delivery_steps }o--o| reasons : "step, reason"
    schema_mismatches }o--|| mismatch_kinds : "kind"
```

A delivery has no table of its own: it is the `suite` and the
`delivery_key` that all its runs share, such as the first run of a day and
its rerun. Which runs count, and which deliveries were expected, are the
team's choices, so they are views and tables of the team's, built on these.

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

Each table's `status` is its own row's: the run's in `runs`, the step's in
`delivery_steps`, the check's in `check_results`. Times end in `_at` and are
UTC timestamps with microseconds. Counts are integers. An observed or
required value is exact text with its type, such as `"0.25"` and `"float"`.
Maps are JSON text with sorted keys: `labels`, `slice`, `slice_types`,
`missing`, `source_details`, the delivery's parameters, and every `details`. So the
runs of one day share one value of `slice` to group by,
`json_extract(slice, '$.day')` reads the day, and
`json_extract(labels, '$.pipeline')` reads a label. An error is flattened
into columns starting with `error_`, such as `error_type` and
`error_message`. The tables keep their columns when empty, so they survive
Parquet.

The same run given twice in one call is kept once, and two different
documents with one run ID raise `ValueError`. Each dimension holds a version
once, however many runs used it.

### Loading the tables into a warehouse

A record never changes once its run is over, so its rows are appended and
never updated. Load each run's rows once, keyed by `run_id`, so that loading
the same record again changes nothing. Partition the facts by the date of
`started_at` and cluster them by `suite`, since most questions are about one
asset over a period. Merge the dimensions on their version key: a new
version adds a row, and a version already stored stays as it is. The
catalogues can be replaced on each load, since they come with the SDK.

## Compare runs under the same rule

A check's ID names the question; its `check_version` says exactly how it was
asked. The version is the SHA-256 of the check's definition, which the record
keeps under `check_definitions`. For `Between("quantity", 1, 100)`, the definition
holds the rule's fields and the expressions it computes:

```python
definition = result.check("between:quantity").definition.to_dict()
print(definition["rule_type"], definition["revision"])
print(definition["definition"]["fields"])
```

```text
between 1
{'column': 'quantity', 'low': 1, 'high': 100}
```

The version changes with the rule's fields, such as a bound, `mostly=`,
`severity=` or its own `where=`; with what it computes; with what counts as
missing in a column it reads, its `where=` included; and with the rule's
revision. Changing the bound from 100 to 200 gives a new version. The version
stays the same when only the check's `name=` or `description=` changes, the
order of `InSet`'s values, the suite's name or `where=`, or the Quollara
version.

Values keep their type, so `100`, `100.0` and `Decimal("100")` give different
versions. The definition writes a float as `{"float": "0.95"}`, a decimal as
`{"decimal": "1.10"}` and a date as `{"date": "2025-05-08"}`, since plain JSON
would not keep them exactly.

The suite's version is the SHA-256 of its check IDs and versions. Reports
show its first 12 characters under Summary; group and join on all 64.

Because a relaxed check gets a new version, a pass because a rule was relaxed
stays apart from a pass because the data was repaired:

```sql
SELECT c.check_id, c.check_version,
       json_extract(d.definition, '$.fields.high') AS high,
       COUNT(*) AS runs,
       SUM(CASE WHEN c.status = 'passed' THEN 1 ELSE 0 END) AS passed
FROM check_results AS c
JOIN check_definitions AS d ON c.check_version = d.check_version
GROUP BY c.check_id, c.check_version, high;
```
