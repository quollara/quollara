# Run records

A run record is the versioned JSON representation of one result. The
application chooses where to save it after the run. Keep the record to explain
a decision after the source changes. It includes the evidence available even
when the run stopped before reading.

## Saving a record

Run the checks and keep the result as a decoded document or JSON text.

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

```python
from pathlib import Path

document = result.to_dict()
path = Path(f"{result.run_id}.json")
path.write_text(qa.report.to_json(result), encoding="utf-8")
```

## Validation

Decode and validate the saved record before using it.

```python
saved = json.loads(path.read_text(encoding="utf-8"))
qa.records.validate(saved)
print(f"Schema version:  {saved['schema_version']}")
print(f"Run status:      {saved['run']['status']}")
```

```text
Schema version:  1
Run status:      failed
```

Use `qa.records.schema()` for the published JSON Schema. The schema version
describes the record format. The run header contains the run ID, suite and
suite version, status, times, labels, missing markers, selection and source and
delivery evidence. Fact lists hold delivery steps, checks, source files,
observed columns, schema mismatches, warnings and engine jobs. An unread file
can have a missing digest. Unknown counts remain missing. Facts carry run IDs.
Check and delivery definitions carry version keys.

## Compare runs under the same rule

Compare a changed bound on the same input.

```python
changed = qa.Suite(
    "orders",
    dataset=orders,
    checks=[
        qa.rules.NotNull("order_id"),
        qa.rules.Between("quantity", 1, 300),
        qa.rules.InSet("status", ["new", "paid", "shipped"]),
    ],
)
other = qa.run(changed, runtime=PolarsRuntime())
for run in (result, other):
    bound = run.check("between:quantity")
    high = bound.definition.to_dict()["definition"]["fields"]["high"]
    print(bound.check_id)
    print(f"  Upper limit:  {high}")
    print(f"  Status:       {bound.status.value}")
print(f"Same suite version:  {result.suite_version == other.suite_version}")
```

```text
between:quantity
  Upper limit:  100
  Status:       failed
between:quantity
  Upper limit:  300
  Status:       passed
Same suite version:  False
```

The check ID identifies a requirement within a suite. Its version hashes the
rule type, revision, fields, measures and relevant missing markers. Changing
the display description or check name leaves the check version intact. Changing
the name changes the ID. The suite version hashes its check ID/version pairs.
It excludes the source and suite row selection. A delivery version identifies
its declaration independently of the run's parameter values.

Compare input identity, selection, outcomes and versions before attributing a
change to the data. Use [Reports](reports.md) to render a record and [Record
tables](record-tables.md) to query a history.
