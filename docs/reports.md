# Reports

A report presents a result in a terminal, notebook or self-contained HTML file.
Render the result after a run or render its decoded record later. A supplier
can see which agreement failed without accessing the source or running the job.

## Text and notebook output

Display the order checks in the task log or notebook.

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
qa.report.show(result, width=100)
```

```text
orders: FAILED

Summary
  Checks            0 passed, 0 warned, 3 failed, 0 errors (3 checks)
  Rows read         4
  Suite version     7fa4eeb992a8

Data
  Dataset           orders
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-11-27T22:26:23+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   not_null:order_id                                                  75%       100%         1
         order_id has no missing values
         1 of 4 rows is missing order_id
FAILED   between:quantity                                                   75%       100%         1
         quantity is between 1 and 100. Rows missing quantity are
         skipped.
         1 of 4 values is outside [1, 100]; values range from 1 to
         250
FAILED   in_set:status                                                      75%       100%         1
         status is one of 'new', 'paid', 'shipped'. Rows missing
         status are skipped.
         1 of 4 values is not in the set

Run
  Run ID            eeacd476-e906-4769-bcc9-74a19ecc98eb
  Started at        2026-11-27T22:26:23+00:00
  Duration          0.01 s
  Runtime           polars
  Quollara version  0.1.0
```

Summary gives the run-level context. Delivery appears when the suite declares
delivery requirements. Data identifies the read. Checks pairs each requirement
with its outcome, unit and message. Run identifies the attempt and labels. A
tolerated row failure can appear on a passed check. A skipped-row note appears
when the skipped count is positive.

Use `qa.report.to_text(result, width=100)` for a logger. A result in a notebook
cell displays HTML. A source link appears when its location can be linked.
In-memory data has no link target.

## Delivery report

Render the delivery finding when a supplier file is absent.

```python
absent = qa.run(
    qa.Suite(
        "supplier",
        dataset=qa.sources.File("orders.csv"),
        checks=[qa.rules.NotNull("order_id")],
        delivery=qa.Delivery(availability=qa.delivery.File()),
    ),
    runtime=PolarsRuntime(),
)
html = qa.report.to_html(absent)
```

## Saved reports

Write a shareable HTML page from a decoded record.

```python
from pathlib import Path

saved = json.loads(qa.report.to_json(result))
Path("orders.html").write_text(qa.report.to_html(saved), encoding="utf-8")
same = qa.report.to_text(saved) == qa.report.to_text(result)
print(f"The saved record gives the same report:  {same}")
```

```text
The saved record gives the same report:  True
```

Rendering validates a decoded record without accessing the source. HTML is
self-contained and needs no JavaScript. The record retains machine-readable
facts such as engine job IDs. Failing and invalid row samples live in the
separate capture view. See [Run records](records.md) and [Results](results.md).
