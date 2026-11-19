# Reports and records

Every run can be shown as a report, and kept as a record. The record is a JSON
document that holds everything the reports show, so a report can be made again
from a saved record, without the data or the suite. Many records become tables
for analysis.

The examples on this page use the quick start's checks:

```python
import json

import quollara as qa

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
result = qa.run(suite)
```

## Reports

```python
qa.report.show(result)              # the terminal, a log, or the HTML report in a notebook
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
Its `labels` are those you gave `run()`, or `{}`. Its `delivery` is what the
run found about the delivery, for a suite with a `delivery=`, and `null`
otherwise (see [checks on the delivery](delivery.md#the-record-of-a-delivery)).

`checks` has one entry per check, with its counts, what it observed and
required, its words and its error. `warnings` has one entry per warning, and
`engine_jobs` one per piece of work the engine ran for the run, in the order
sent. `definitions` holds each check's definition once. Each check, warning
and engine job carries the run's `run_id` and its `position`, so it keeps its
run and its order when the document is split into tables. A value that is not
known is `null`; it never becomes zero.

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

`qa.records.to_tables()` turns many saved documents into six Arrow tables:
`runs`, `deliveries`, `check_results`, `warnings`, `engine_jobs` and
`check_definitions`. A run whose suite has no delivery has no row in
`deliveries`.

```python
tables = qa.records.to_tables([saved])
for name, table in tables.items():
    print(f"{name}: {table.num_rows} rows")
```

```text
runs: 1 rows
deliveries: 0 rows
check_results: 3 rows
warnings: 0 rows
engine_jobs: 0 rows
check_definitions: 3 rows
```

The tables have the same columns every time, even when empty, so they survive
Parquet. Counts are integers. An observed or required value is exact text with
its type, such as `"0.25"` and `"float"`, and times are in UTC. An error's
`details` and a definition are JSON text, and so are `slice` and
`slice_types`, with their keys sorted, so the runs of one day share one value
of `slice` to group by, and `json_extract(slice, '$.day')` reads the day.
`labels` is JSON text too, so `json_extract(labels, '$.pipeline')` reads a
label.

The same run given twice in one call is kept once; two different documents
with one run ID raise `ValueError`. Storing the tables, and keeping each run
once across calls, is up to your application.

## Compare runs under the same rule

A check's ID names the question; its `check_version` says exactly how it was
asked. The version is the SHA-256 of the check's definition, which the record
keeps under `definitions`. For `Between("quantity", 1, 100)`, the definition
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
`severity=` or its own `where=`; with what it computes; and with the rule's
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
